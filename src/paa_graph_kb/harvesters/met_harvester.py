"""
Harvest Greek and Roman antiquities from The Met Collection API into staging RDF.

    paa-met-harvester --out data/staging/met_staging.ttl --limit 50
    paa-met-harvester --out data/staging/met_staging.ttl            # whole department (~33k objects)

Records are cached as JSON under MET_OBJ_DIR (default data/met/objects) by the base Client,
so a rerun only fetches what is missing.
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
from urllib.parse import quote
from typing import Any, Iterable, Optional

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from paa_graph_kb.clients.met_client import GREEK_AND_ROMAN_ART, MetClient
from paa_graph_kb.harvesters import Harvester
from paa_graph_kb.harvesters.attributions import (ID, Maker, Record, one_name_each, report_unlisted, sha, split_name,
                                                  stage_attributions)
from paa_graph_kb.models.met.models import MetObject
from paa_graph_kb.vocabularies.external_iris import canonical_iri
from paa_graph_kb.vocabularies.wordings import Field, stage_concepts

STG = Namespace("https://aa.perseus.org/staging#")
EXS = Namespace("https://aa.perseus.org/staging/")


def _iri(value: str) -> URIRef:
    """URIRef that survives Turtle serialization and strict parsers (GraphDB/RDF4J): Met URLs can contain
    spaces, brackets and other characters that are not legal in an IRI outside an IPv6 host. Getty and
    Wikidata page URLs are first turned into the concept/entity IRIs those vocabularies publish."""
    return URIRef(quote(canonical_iri(str(value)), safe="/:?#@!$&'()*+,;=%-._~"))


def _lit(text: str) -> Literal:
    return Literal(text, lang="en") if all(ord(c) < 128 for c in text) else Literal(text)


def met_object_to_staging(g: Graph, obj: MetObject, source: str = "met") -> None:
    """Map every documented Met object field onto stg: properties.

    HAM-equivalent fields reuse the properties object_to_staging() emits; the rest use the
    "Met Collection API fields" block of stg_vocab.ttl. Empty values produce no triple.
    """
    s = EXS[f"o/{source}:{obj.objectID}"]
    g.add((s, RDF.type, STG.Object))
    g.add((s, STG.source, Literal(source)))
    g.add((s, STG.objectid, Literal(obj.objectID, datatype=XSD.integer)))

    # --- flags -----------------------------------------------------------------
    g.add((s, STG.isHighlight, Literal(obj.isHighlight)))
    g.add((s, STG.isPublicDomain, Literal(obj.isPublicDomain)))
    g.add((s, STG.isTimelineWork, Literal(obj.isTimelineWork)))

    # --- identifiers / institutional ---------------------------------------------
    for value, prop in (
        (obj.accessionNumber, STG.objectnumber), (obj.department, STG.department),
        (obj.repository, STG.repository), (obj.GalleryNumber, STG.galleryNumber),
        (obj.rightsAndReproduction, STG.rightsStatement), (obj.creditLine, STG.creditline),
        (obj.dimensions, STG.dimensions), (obj.objectDate, STG.dated), (obj.classification, STG.classification),
    ):
        if value:
            g.add((s, prop, Literal(value)))
    if obj.accessionYear is not None:
        g.add((s, STG.accessionyear, Literal(obj.accessionYear, datatype=XSD.integer)))
    if obj.metadataDate:
        g.add((s, STG.metadataDate, Literal(obj.metadataDate, datatype=XSD.dateTime)))
    for value, prop in (
        (obj.objectURL, STG.catalogPage), (obj.linkResource, STG.linkResource),
        (obj.objectWikidata_URL, STG.wikidataId),
    ):
        if value:
            g.add((s, prop, _iri(value)))

    # The Met, like HAM, gives 0 and 0 for an object without a date range
    begin, end = ((None, None) if obj.objectBeginDate == 0 and obj.objectEndDate == 0
                  else (obj.objectBeginDate, obj.objectEndDate))

    # --- names, culture, type, material, period -----------------------------------
    for value, prop in (
        (obj.title, STG.title), (obj.culture, STG.culture), (obj.period, STG.periodLabel),
        (obj.dynasty, STG.dynasty), (obj.reign, STG.reign), (obj.portfolio, STG.portfolio),
        (obj.medium, STG.material),
    ):
        if value:
            g.add((s, prop, _lit(value)))
    for label in (obj.objectName, obj.classification):
        if label:
            g.add((s, STG.typeLabel, _lit(label)))
    stage_concepts(g, s, (
        Field("culture", obj.culture, "cultures", STG.cultureAAT),
        Field("object type", obj.objectName, "object_types", STG.aatType),
        Field("object type", obj.classification, "classifications", STG.aatType),
        Field("material", obj.medium, "materials", STG.materialAAT),
    ), latest=end)

    # --- dating ------------------------------------------------------------------
    if begin is not None:
        g.add((s, STG.datebegin, Literal(begin, datatype=XSD.integer)))
    if end is not None:
        g.add((s, STG.dateend, Literal(end, datatype=XSD.integer)))

    # --- geography: each level, plus one combined label (most specific first) ---------
    if obj.geographyType:
        g.add((s, STG.geographyType, Literal(obj.geographyType)))
    levels = (
        (obj.locus, STG.locus), (obj.locale, STG.locale), (obj.subregion, STG.subregion),
        (obj.region, STG.region), (obj.city, STG.city), (obj.county, STG.county),
        (obj.state, STG.state), (obj.country, STG.country),
    )
    for value, prop in levels:
        if value:
            g.add((s, prop, _lit(value)))
    place = ", ".join(v for v, _ in levels if v)
    if place:
        g.add((s, STG.placeLabel, _lit(place)))
    if obj.excavation:
        g.add((s, STG.excavation, Literal(obj.excavation)))
    if obj.river:
        g.add((s, STG.river, _lit(obj.river)))

    # --- measurements (cm; weights kg). dimensionsParsed is the same data in an older shape ---
    elements: list[tuple[Any, Any, dict[Any, Any]]] = [
        (m.elementName, m.elementDescription, m.elementMeasurements or {})
        for m in obj.measurements or []
    ] or [
        (d.get("element"), None, {d.get("dimensionType"): d.get("dimension")})
        for d in (obj.dimensionsParsed if isinstance(obj.dimensionsParsed, list) else [])
        if isinstance(d, dict)
    ]
    n = 0
    for element, description, values in elements:
        for mtype, value in values.items():
            if not isinstance(value, (int, float)):
                continue
            node = _iri(f"https://aa.perseus.org/staging/measurement/{source}:{obj.objectID}/{n}")
            n += 1
            g.add((s, STG.hasMeasurement, node))
            g.add((node, STG.measurementType, Literal(mtype)))
            g.add((node, STG.measurementValue, Literal(value, datatype=XSD.decimal)))
            g.add((node, STG.measurementUnit, Literal("kg" if str(mtype).lower().startswith("weight") else "cm")))
            if element:
                g.add((node, STG.measurementElement, Literal(element)))
            if description:
                g.add((node, STG.measurementDescription, Literal(description)))

    # --- images --------------------------------------------------------------------
    if obj.primaryImage:
        g.add((s, STG.primaryImage, _iri(obj.primaryImage)))
    if obj.primaryImageSmall:
        g.add((s, STG.primaryImageSmall, _iri(obj.primaryImageSmall)))
    for i, url in enumerate([u for u in (obj.primaryImage, *obj.additionalImages) if u]):
        img = _iri(f"https://aa.perseus.org/staging/image/{source}:{obj.objectID}/{i}")
        g.add((s, STG.hasImage, img))
        g.add((img, STG.baseImageURL, _iri(url)))
        g.add((img, STG.displayOrder, Literal(i, datatype=XSD.integer)))
        if obj.rightsAndReproduction:
            g.add((img, STG.copyright, Literal(obj.rightsAndReproduction)))

    # --- subjects ------------------------------------------------------------------
    # One node per tag, so each term keeps its own AAT and Wikidata links (flat properties on the
    # object are unordered and lose which link belongs to which term).
    for i, tag in enumerate(obj.tags or []):
        if not (tag.term or tag.AAT_URL or tag.Wikidata_URL):
            continue
        node = URIRef(f"https://aa.perseus.org/staging/subject/{source}:{obj.objectID}/{i}")
        g.add((s, STG.hasSubject, node))
        if tag.term:
            g.add((node, STG.subject, _lit(tag.term)))
        if tag.AAT_URL:
            g.add((node, STG.subjectAAT, _iri(tag.AAT_URL)))
        if tag.Wikidata_URL:
            g.add((node, STG.subjectWikidata, _iri(tag.Wikidata_URL)))

    _stage_makers(g, s, obj, source)


def _stage_makers(g: Graph, s: URIRef, obj: MetObject, source: str) -> None:
    """The constituents. A constituent's name includes the wording around it ("Attributed to the Amasis Painter").
    The artist* fields give wording and name apart, for the first constituent only."""
    constituents = [c for c in obj.constituents or [] if c.constituentID is not None and c.name]
    first = next((i for i, c in enumerate(constituents) if obj.artistDisplayName and
                  (c.name or "").endswith(obj.artistDisplayName)), None)
    records, links = [], []
    for i, c in enumerate(constituents):
        if i == first and obj.artistDisplayName:
            before, name = obj.artistPrefix or "", obj.artistDisplayName
            if not before:
                before, name = split_name(name)
            text = " ".join(filter(None, (c.name, obj.artistSuffix)))
            records.append(Record(name, before, obj.artistSuffix or "", text, obj.artistRole or c.role))
        else:
            before, name = split_name(c.name or "")
            records.append(Record(name.removeprefix("the "), before, "", c.name or "", c.role))
        links.append((c.constituentULAN_URL, c.constituentWikidata_URL, c.gender, str(c.constituentID)))
    if obj.artistDisplayName and first is None:  # no constituent describes the artist
        text = " ".join(filter(None, (obj.artistPrefix, obj.artistDisplayName, obj.artistSuffix)))
        first = 0
        records.insert(0, Record(obj.artistDisplayName, obj.artistPrefix or "", obj.artistSuffix or "", text,
                                 obj.artistRole))
        links.insert(0, (obj.artistULAN_URL, obj.artistWikidata_URL, obj.artistGender, f"{obj.objectID}-artist"))

    def maker_of(i: int, name: str, group: bool) -> Maker:
        """One address per artist: the ULAN number, or the name where there is none."""
        ulan, wikidata, gender, key = links[i]
        ulan_iri = _iri(ulan) if ulan else None
        iri = URIRef(f"{ID}{'group' if group else 'person'}/"
                     + sha(f"ulan|{ulan_iri}" if ulan_iri else f"met|name|{name.lower()}"))
        node = URIRef(f"https://aa.perseus.org/staging/person/{source}:{key}/{int(sha(name)[:8], 16)}")
        details = [(ulan_iri, STG.ulanId), (_iri(wikidata) if wikidata else None, STG.wikidataId),
                   (Literal(gender) if gender else None, STG.personGender)]
        if i == first:
            details += [(Literal(value) if value else None, prop) for value, prop in (
                (obj.artistDisplayBio, STG.personDisplayBio), (obj.artistAlphaSort, STG.personAlphaSort),
                (obj.artistNationality, STG.personCulture), (obj.artistGender, STG.personGender))]
            details += [(_iri(value) if value else None, prop) for value, prop in (
                (obj.artistULAN_URL, STG.ulanId), (obj.artistWikidata_URL, STG.wikidataId))]
            details += [(Literal(int(value), datatype=XSD.integer), prop) for value, prop in (
                (obj.artistBeginDate, STG.personDateBegin), (obj.artistEndDate, STG.personDateEnd))
                if value and value.lstrip("-").isdigit()]
        for value, prop in details:
            if value is not None:
                g.add((node, prop, value))
        return Maker(node, iri)

    stage_attributions(g, s, records, maker_of)


class MetHarvester(Harvester):
    def __init__(self, client: Optional[MetClient] = None) -> None:
        self.client = client or MetClient()

    def fetch(
        self,
        limit: Optional[int] = None,
        department_id: int = GREEK_AND_ROMAN_ART,
        **kwargs,
    ) -> Iterable[MetObject]:
        ids = self.client.object_ids(department_id)
        return self.client.iter_objects(ids, limit=limit)

    def stage(self, records: Iterable[MetObject], out_path: Path) -> Graph:
        g = Graph()
        g.bind("stg", STG)
        g.bind("exs", EXS)
        for obj in records:
            met_object_to_staging(g, obj)
        one_name_each(g)
        report_unlisted(g)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        return g


def main() -> None:
    ap = argparse.ArgumentParser(description="Harvest Met Greek and Roman Art objects into staging RDF.")
    ap.add_argument("--out", type=Path, default=Path("data/staging/met_staging.ttl"))
    ap.add_argument("--department", type=int, default=GREEK_AND_ROMAN_ART)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    MetHarvester(MetClient(use_cache=not args.no_cache)).run(
        args.out, limit=args.limit, department_id=args.department
    )


if __name__ == "__main__":
    main()
