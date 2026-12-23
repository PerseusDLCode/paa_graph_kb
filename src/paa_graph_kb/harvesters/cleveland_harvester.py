"""
Harvest Greek and Roman art from the Cleveland Museum of Art Open Access API into staging RDF.

    python -m paa_graph_kb.harvesters.cleveland_harvester --out data/staging/cleveland_staging.ttl

The answer is cached as JSON under CLEVELAND_OBJ_DIR (default data/cleveland/objects), so a rerun
rebuilds the same staging file without asking the museum. --no-cache fetches again.

Staged but not yet in any template: stg:findspot, stg:collection. Not staged: exhibitions, full
citations, inscriptions, "did you know", parsed dimensions (all in the cached JSON).
"""

from __future__ import annotations

import argparse
import html
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from paa_graph_kb.clients.cleveland_client import GREEK_AND_ROMAN_ART, ClevelandClient
from paa_graph_kb.harvesters import Harvester
from paa_graph_kb.harvesters.met_harvester import EXS, STG, _aat, _iri, _lit
from paa_graph_kb.models.cleveland.models import ClevelandArtwork, Creator
from paa_graph_kb.vocabularies.external_iris import cleveland_object_iri

SOURCE = "cleveland"
MUSEUM = "Cleveland Museum of Art"

# Qualifiers that name the maker. The rest ("manner of", "near the", "circle of", ...) stay text until
# track-a/attribution-qualifiers. "and" marks the second of two makers.
DIRECT = {None, "attributed to", "signed by", "and"}
_GROUP = re.compile(r"\b(group|class|workshop)\b", re.I)
# No AAT link for doubtful terms, nor for three that the tables would link wrongly because only a shorter
# term is in them: "South Italian" (to modern Italian), electrum (to silver), "Greco-Roman" (to Roman).
_NO_LINK = re.compile(r"\?|\bor\b|\bpossibly\b|south italian|electrum|greco-roman", re.I)
# A forgery, or a work "in the style of" a culture, is not of that culture. The statement keeps the wording.
_NOT_OF = re.compile(r"forgery|\bstyle\b", re.I)
_BAPD = re.compile(r"\bBAPD\s*#?\s*(\d+)")


def plain(text: str) -> str:
    """Museum HTML ("<em>komasts</em>") as plain text."""
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def linkable(term: Optional[str]) -> str:
    return "" if not term or _NO_LINK.search(term) else term


def is_group(name: str) -> bool:
    """"Leagros Group", "Class K": a group. "Painter N, Thiasos Group": a painter."""
    return bool(_GROUP.search(name)) and "painter" not in name.lower()


def names_makers(creators: list[Creator]) -> bool:
    """False if any creator is an alternative: "X or Y" names no one, so all of it stays text."""
    return all(c.qualifier != "or" for c in creators)


def artwork_to_staging(g: Graph, obj: ClevelandArtwork) -> None:
    s = EXS[f"o/{SOURCE}:{obj.id}"]
    g.add((s, RDF.type, STG.Object))
    g.add((s, STG.source, Literal(SOURCE)))
    g.add((s, STG.objectid, Literal(obj.id, datatype=XSD.integer)))
    g.add((s, STG.objectIRI, URIRef(cleveland_object_iri(obj.accession_number))))
    if obj.cover_accession_number:
        g.add((s, STG.partOf, URIRef(cleveland_object_iri(obj.cover_accession_number))))

    for value, prop in (
        (obj.accession_number, STG.objectnumber), (obj.creditline, STG.creditline),
        (obj.measurements, STG.dimensions), (obj.creation_date, STG.dated),
        (obj.type, STG.classification), (obj.collection, STG.collection),
        # With the museum's name: templates key a department on its name alone, and the Met has the same one.
        (f"{MUSEUM}, {obj.department}" if obj.department else None, STG.department),
    ):
        if value:
            g.add((s, prop, Literal(value)))
    culture = "; ".join(obj.culture)
    for value, prop in (
        (obj.title, STG.title), (culture, STG.culture), (obj.technique, STG.material),
        (obj.type, STG.typeLabel), (obj.find_spot, STG.findspot),
    ):
        if value:
            g.add((s, prop, _lit(plain(value))))
    if obj.type != "Forgery" and not _NOT_OF.search(culture):
        _aat(g, s, STG.cultureAAT, linkable(culture), "cultures")
    _aat(g, s, STG.aatType, linkable(obj.type), "object_types")
    _aat(g, s, STG.materialAAT, linkable(obj.technique), "materials")

    for number, prop in ((obj.creation_date_earliest, STG.datebegin), (obj.creation_date_latest, STG.dateend)):
        if number is not None:
            g.add((s, prop, Literal(number, datatype=XSD.integer)))
    if obj.accession_date:
        g.add((s, STG.accessionyear, Literal(int(obj.accession_date[:4]), datatype=XSD.integer)))

    if obj.description:
        g.add((s, STG.description, _lit(plain(obj.description))))
    owners = [f"{plain(p.description)} ({p.date})" if p.date else plain(p.description)
              for p in obj.provenance if p.description]
    if owners:
        g.add((s, STG.provenance, _lit("; ".join(owners))))
    for number_text in sorted({m for c in obj.citations for m in _BAPD.findall(c.page_number or "")}):
        # the form HAM uses, so that the same vase number reads the same in both
        g.add((s, STG.standardreferencenumber, Literal(f"Beazley Archive Database #{number_text}")))

    # --- makers: the museum's words always; a link only where they name the maker ---------
    if obj.creators:
        text = " ".join(" ".join(filter(None, (c.qualifier, c.description or c.name))) for c in obj.creators)
        g.add((s, STG.attribution, _lit(text[0].upper() + text[1:])))
    if names_makers(obj.creators):
        for c in obj.creators:
            if c.qualifier in DIRECT:
                maker = URIRef(f"https://aa.perseus.org/staging/person/{SOURCE}:{c.id}")
                g.add((s, STG.madeBy, maker))
                g.add((maker, RDF.type, STG.Group if is_group(c.name) else STG.Person))
                g.add((maker, STG.personName, Literal(c.name)))

    # --- images: the largest JPEG (the full size is a TIFF) --------------------------------
    n = 0
    for image in ([obj.images] if obj.images else []) + obj.alternate_images:
        file = image.print if image.print and image.print.url else image.web
        if not (file and file.url):
            continue
        node = URIRef(f"https://aa.perseus.org/staging/image/{SOURCE}:{obj.id}/{n}")
        g.add((s, STG.hasImage, node))
        g.add((node, STG.baseImageURL, _iri(file.url)))
        g.add((node, STG.displayOrder, Literal(n, datatype=XSD.integer)))
        if obj.share_license_status:
            g.add((node, STG.copyright, Literal(obj.share_license_status)))
        n += 1


class ClevelandHarvester(Harvester):
    def __init__(self, client: Optional[ClevelandClient] = None) -> None:
        self.client = client or ClevelandClient()

    def fetch(self, limit: Optional[int] = None, department: str = GREEK_AND_ROMAN_ART,  # type: ignore[override]
              **kwargs: Any) -> Iterable[ClevelandArtwork]:
        return self.client.artworks(department)[:limit]

    def stage(self, records: Iterable[ClevelandArtwork], out_path: Path) -> Graph:
        g = Graph()
        g.bind("stg", STG)
        g.bind("exs", EXS)
        for obj in records:
            artwork_to_staging(g, obj)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        return g


def main() -> None:
    ap = argparse.ArgumentParser(description="Harvest Cleveland's Greek and Roman art into staging RDF.")
    ap.add_argument("--out", type=Path, default=Path("data/staging/cleveland_staging.ttl"))
    ap.add_argument("--no-cache", action="store_true")
    args = ap.parse_args()
    harvester = ClevelandHarvester(ClevelandClient(use_cache=not args.no_cache))
    harvester.stage(harvester.fetch(), args.out).serialize(destination=args.out, format="turtle")


if __name__ == "__main__":
    main()
