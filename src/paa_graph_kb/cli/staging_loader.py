from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from pathlib import Path
from typing import Optional

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from paa_graph_kb.clients.ham_client import HAMClient
from paa_graph_kb.models.ham.models import HAMObject, HAMPublication, PersonRef
from paa_graph_kb.harvesters.attributions import ID, Maker, Record, report_unlisted, split_name, stage_attributions
from paa_graph_kb.snapshots import built_from_cache
from paa_graph_kb.vocabularies.aat_tables import attribution_rules, coin_people, coin_roles, tables_provenance
from paa_graph_kb.vocabularies.external_iris import canonical_iri
from paa_graph_kb.vocabularies.wordings import Field, part_node, stage_concepts

STG = Namespace("https://aa.perseus.org/staging#")
EXS = Namespace("https://aa.perseus.org/staging/")
# HAM's roles for who made the object
MAKER_ROLES = ("Artist", "Alternative attribution", "Previous attribution")
COIN_ROLE = "Coin Constituent"  # rulers, moneyers, cities; not makers


def _safe_lang_literal(text: str) -> Literal:
    # best-effort language tagging
    if text and all(ord(ch) < 128 for ch in text):
        return Literal(text, lang="en")
    return Literal(text)


def object_to_staging(g: Graph, obj: HAMObject, source: str = "ham") -> None:
    sid = f"o/{source}:{obj.objectid}"
    s = EXS[sid]
    g.add((s, RDF.type, STG.Object))
    g.add((s, STG.source, Literal(source)))
    g.add((s, STG.objectid, Literal(obj.objectid, datatype=XSD.integer)))

    # Titles
    if obj.title:
        g.add((s, STG.title, _safe_lang_literal(obj.title)))
    if obj.titles:
        for t in obj.titles:
            if t.title:
                g.add((s, STG.title, _safe_lang_literal(t.title)))

    # Culture
    if obj.culture:
        g.add((s, STG.culture, _safe_lang_literal(obj.culture)))

    # Worktypes
    if obj.worktypes:
        for wt in obj.worktypes:
            if wt.worktype:
                g.add((s, STG.typeLabel, _safe_lang_literal(wt.worktype)))

    # Classification
    if obj.classification:
        g.add((s, STG.typeLabel, _safe_lang_literal(obj.classification)))

    # Materials
    if obj.medium:
        g.add((s, STG.material, _safe_lang_literal(obj.medium)))

    # Techniques
    if obj.technique:
        g.add((s, STG.technique, _safe_lang_literal(obj.technique)))

    # HAM gives 0 and 0 for an object without a date range
    begin, end = (None, None) if obj.datebegin == 0 and obj.dateend == 0 else (obj.datebegin, obj.dateend)

    # AAT concepts: plain links for what HAM is sure of, doubtful statements for the rest
    stage_concepts(g, s, (
        Field("culture", obj.culture, "cultures", STG.cultureAAT),
        *(Field("object type", wt.worktype, "object_types", STG.aatType) for wt in obj.worktypes or []),
        Field("object type", obj.classification, "classifications", STG.aatType),
        Field("material", obj.medium, "materials", STG.materialAAT),
        Field("technique", obj.technique, "techniques", STG.techniqueAAT),
    ), latest=end)

    # Period
    if obj.periodid is not None:
        g.add((s, STG.periodId, Literal(obj.periodid, datatype=XSD.integer)))
    if obj.period:
        g.add((s, STG.periodLabel, _safe_lang_literal(obj.period)))

    # Representations
    if obj.seeAlso:
        for it in obj.seeAlso:
            if it.type and "IIIF" in it.type.upper() and it.id:
                g.add((s, STG.iiifManifest, URIRef(str(it.id))))
    if obj.primaryimageurl:
        g.add((s, STG.primaryImage, URIRef(str(obj.primaryimageurl))))

    # Catalog page
    if obj.url:
        g.add((s, STG.catalogPage, URIRef(str(obj.url))))

    # Notes
    if obj.creditline:
        g.add((s, STG.creditline, Literal(obj.creditline)))
    if obj.provenance:
        g.add((s, STG.provenance, Literal(obj.provenance)))

    # Dimensions
    if obj.dimensions:
        g.add((s, STG.dimensions, Literal(obj.dimensions)))

    # Additional textual descriptions
    if obj.description:
        g.add((s, STG.description, Literal(obj.description)))
    if obj.commentary:
        g.add((s, STG.commentary, Literal(obj.commentary)))
    if obj.labeltext:
        g.add((s, STG.labeltext, Literal(obj.labeltext)))

    # Identifiers
    if obj.objectnumber:
        g.add((s, STG.objectnumber, Literal(obj.objectnumber)))
    if obj.standardreferencenumber:
        g.add((s, STG.standardreferencenumber, Literal(obj.standardreferencenumber)))

    # Dating information
    if begin is not None:
        g.add((s, STG.datebegin, Literal(begin, datatype=XSD.integer)))
    if end is not None:
        g.add((s, STG.dateend, Literal(end, datatype=XSD.integer)))
    if obj.dated:
        g.add((s, STG.dated, Literal(obj.dated)))
    if obj.century:
        g.add((s, STG.century, Literal(obj.century)))

    # Classification
    if obj.classification:
        g.add((s, STG.classification, Literal(obj.classification)))
    if obj.style:
        g.add((s, STG.style, Literal(obj.style)))

    # Department/Division
    if obj.department:
        g.add((s, STG.department, Literal(obj.department)))
    if obj.division:
        g.add((s, STG.division, Literal(obj.division)))

    # Colors
    if obj.colors:
        for color in obj.colors:
            if color.color:
                g.add((s, STG.colorName, Literal(color.color)))
                if color.spectrum:
                    # Store hex value as additional property
                    color_bn = URIRef(
                        f"https://aa.perseus.org/staging/color/{obj.objectid}/{color.color}"
                    )
                    g.add((color_bn, STG.hexValue, Literal(color.spectrum)))
                    g.add((s, STG.hasColor, color_bn))

    # Accession information
    if obj.accessionyear is not None:
        g.add((s, STG.accessionyear, Literal(obj.accessionyear, datatype=XSD.integer)))
    if obj.accessionmethod:
        g.add((s, STG.accessionmethod, Literal(obj.accessionmethod)))

    # Image metadata
    if obj.images:
        for img in obj.images:
            if img.imageid:
                # Create image node
                img_node = URIRef(
                    f"https://aa.perseus.org/staging/image/{obj.objectid}/{img.imageid}"
                )
                g.add((s, STG.hasImage, img_node))
                g.add(
                    (img_node, STG.imageid, Literal(img.imageid, datatype=XSD.integer))
                )

                # Image URLs
                if img.baseimageurl:
                    g.add((img_node, STG.baseImageURL, URIRef(str(img.baseimageurl))))
                # HAM stopped giving iiifbaseuri in 2026: its image address is now the IIIF service itself
                if iiif := img.iiifbaseuri or img.baseimageurl:
                    g.add((img_node, STG.iiifBaseURI, URIRef(str(iiif))))

                # Image dimensions
                if img.width:
                    g.add(
                        (
                            img_node,
                            STG.imageWidth,
                            Literal(img.width, datatype=XSD.integer),
                        )
                    )
                if img.height:
                    g.add(
                        (
                            img_node,
                            STG.imageHeight,
                            Literal(img.height, datatype=XSD.integer),
                        )
                    )

                # Image format
                if img.format:
                    g.add((img_node, STG.imageFormat, Literal(img.format)))

                # Textual metadata
                if img.description:
                    g.add((img_node, STG.imageDescription, Literal(img.description)))
                if img.alttext:
                    g.add((img_node, STG.altText, Literal(img.alttext)))
                if img.publiccaption:
                    g.add((img_node, STG.publicCaption, Literal(img.publiccaption)))

                # Copyright
                if img.copyright:
                    g.add((img_node, STG.copyright, Literal(img.copyright)))

                # Additional metadata
                if img.technique:
                    g.add((img_node, STG.imageTechnique, Literal(img.technique)))
                if img.renditionnumber:
                    g.add((img_node, STG.renditionNumber, Literal(img.renditionnumber)))
                if img.displayorder is not None:
                    g.add(
                        (
                            img_node,
                            STG.displayOrder,
                            Literal(img.displayorder, datatype=XSD.integer),
                        )
                    )

                # Image date (when the image was created)
                if img.image_date:
                    g.add(
                        (
                            img_node,
                            STG.imageDate,
                            Literal(img.image_date, datatype=XSD.date),
                        )
                    )

    # Makers. HAM's prefix ("After") belongs to this object; the person node is shared by all of a person's objects.
    makers = [p for p in obj.people or [] if p.personid and p.name and p.role in MAKER_ROLES]

    def maker_of(i: int, name: str, group: bool) -> Maker:
        personid = makers[i].personid
        return Maker(URIRef(f"https://aa.perseus.org/staging/person/{personid}"), URIRef(f"{ID}person/{personid}"))

    def name_of(p: PersonRef) -> tuple[str, str]:
        """(wording, name). One of HAM's names holds the wording: "Attributed to The Woman Painter"."""
        before, name = split_name(p.name or "")
        rule = attribution_rules().get(("before", before.lower().removesuffix(" the")))
        return (before, name) if rule and rule.rule != "member" and not p.prefix else (p.prefix or "", p.name or "")

    # A former or alternative attribution without a prefix goes by its role, so that it is never read as "by"
    stage_attributions(g, s, [
        Record(name_of(p)[1], name_of(p)[0] or ("" if p.role == "Artist" else p.role or ""),
               text=p.displayname or p.name or "", role=p.role) for p in makers], maker_of)

    on_coin = stage_coin_people(g, s, obj)

    # The other people (on coins, overseers); and what HAM says of a person, makers included
    named = {str(n) for a in g.objects(s, STG.hasAttribution) for n in g.objects(a, STG.maker)}
    if obj.people:
        for person in obj.people:
            if person.personid:
                # Create person node
                person_node = URIRef(
                    f"https://aa.perseus.org/staging/person/{person.personid}"
                )
                if person.role in MAKER_ROLES:
                    if str(person_node) not in named:  # text only: the graph has no such person
                        continue
                elif person.role == COIN_ROLE:
                    if person_node not in on_coin:
                        continue
                    group = coin_people().get(str(person.personid)) == "group"
                    g.add((person_node, RDF.type, STG.Group if group else STG.Person))
                else:
                    g.add((s, STG.hasPerson, person_node))
                    g.add((person_node, RDF.type, STG.Person))
                    if person.role:
                        g.add((person_node, STG.personRole, Literal(person.role)))
                g.add(
                    (person_node, STG.personid, Literal(person.personid, datatype=XSD.integer))
                )

                # Person identity
                if person.name and person.role not in MAKER_ROLES:  # a maker's name is staged above
                    g.add((person_node, STG.personName, Literal(person.name)))
                if person.culture:
                    g.add((person_node, STG.personCulture, Literal(person.culture)))
                if person.displaydate:
                    g.add((person_node, STG.personDisplayDate, Literal(person.displaydate)))

                # Person places
                if person.birthplace:
                    g.add((person_node, STG.personBirthPlace, Literal(person.birthplace)))
                if person.deathplace:
                    g.add((person_node, STG.personDeathPlace, Literal(person.deathplace)))


def stage_coin_people(g: Graph, s: URIRef, obj: HAMObject) -> set[URIRef]:
    """Stage HAM's "Coin Constituent" entries, one node each: HAM's words, the person if there is one, and a role if
    HAM's prefix states one (forum: track-a/coin-rulers). Returns the nodes of the persons."""
    persons = set()
    entries = [p for p in obj.people or [] if p.role == COIN_ROLE and p.personid and p.name]
    for i, (personid, prefix, name) in enumerate(dict.fromkeys(
            (p.personid, (p.prefix or "").strip(), (p.name or "").strip()) for p in entries)):
        node = part_node(s, "constituent", i)
        g.add((s, STG.hasConstituent, node))
        g.add((node, STG.constituentText, _safe_lang_literal(f"{COIN_ROLE}: {prefix} {name}".replace("  ", " "))))
        if prefix and prefix not in coin_roles():
            g.add((node, STG.unlistedPrefix, Literal(prefix)))
        if coin_people().get(str(personid)) in ("nobody", "several"):
            continue
        person = URIRef(f"https://aa.perseus.org/staging/person/{personid}")
        persons.add(person)
        g.add((node, STG.constituent, person))
        if role := coin_roles().get(prefix):
            g.add((node, STG.constituentRole, Literal(role)))
    return persons


def report_unlisted_prefixes(g: Graph) -> None:
    found = Counter(str(p) for p in g.objects(None, STG.unlistedPrefix))
    if found:
        print("⚠️  Prefixes of people on coins that coin_roles.csv does not have; kept as text only:")
        for prefix, n in found.most_common():
            print(f"    {n:5}  {prefix}")


def enrich_persons_with_authorities(g: Graph, client: HAMClient, limit: Optional[int] = None) -> int:
    """
    Fetch full person records from HAM /person endpoint and add authority IDs to existing person nodes.

    Args:
        g: The RDF graph containing person nodes
        client: HAMClient instance
        limit: Optional limit on number of persons to enrich

    Returns:
        Number of persons enriched with authority data
    """
    # Collect all person IDs from the graph
    person_ids = set()
    for s, p, o in g.triples((None, STG.personid, None)):
        person_ids.add(int(str(o)))

    if not person_ids:
        print("No person nodes found in graph to enrich")
        return 0

    enriched = 0
    print(f"Found {len(person_ids)} unique persons in graph, fetching full records...")

    # Fetch full person records for each personid
    for personid in person_ids:
        if limit and enriched >= limit:
            break

        try:
            # Fetch person by ID using the API
            # We'll iterate with a filter on the exact ID
            persons = list(client.iter_people(params={"id": personid}, limit=1))

            if not persons:
                continue

            person = persons[0]
            person_node = URIRef(f"https://aa.perseus.org/staging/person/{personid}")

            # Add additional fields from full person record
            if person.alphasort:
                g.add((person_node, STG.personAlphaSort, Literal(person.alphasort)))
            if person.gender:
                g.add((person_node, STG.personGender, Literal(person.gender)))

            # Add detailed date information
            if person.datebegin is not None:
                g.add((person_node, STG.personDateBegin, Literal(person.datebegin, datatype=XSD.integer)))
            if person.dateend is not None:
                g.add((person_node, STG.personDateEnd, Literal(person.dateend, datatype=XSD.integer)))
            if person.birthyear is not None:
                g.add((person_node, STG.personBirthYear, Literal(person.birthyear, datatype=XSD.integer)))
            if person.deathyear is not None:
                g.add((person_node, STG.personDeathYear, Literal(person.deathyear, datatype=XSD.integer)))

            # Add authority identifiers - these are the key enrichments!
            if person.lcnaf_id:
                # LCNAF URIs: http://id.loc.gov/authorities/names/{id}
                lcnaf_uri = URIRef(f"http://id.loc.gov/authorities/names/{person.lcnaf_id}")
                g.add((person_node, STG.lcnafId, lcnaf_uri))

            if person.ulan_id:
                # ULAN URIs: http://vocab.getty.edu/ulan/{id}
                ulan_uri = URIRef(canonical_iri(f"http://vocab.getty.edu/ulan/{person.ulan_id}"))
                g.add((person_node, STG.ulanId, ulan_uri))

            if person.viaf_id:
                # VIAF URIs: http://viaf.org/viaf/{id}
                viaf_uri = URIRef(f"http://viaf.org/viaf/{person.viaf_id}")
                g.add((person_node, STG.viafId, viaf_uri))

            if person.wikidata_id:
                # Wikidata URIs: http://www.wikidata.org/entity/{id}
                wikidata_uri = URIRef(canonical_iri(f"http://www.wikidata.org/entity/{person.wikidata_id}"))
                g.add((person_node, STG.wikidataId, wikidata_uri))

            if person.wikipedia_id:
                # Wikipedia URLs are stored as-is or constructed
                # HAM stores the page title, construct full URL
                # Note: This is a simplification, real Wikipedia IDs might need more careful handling
                wikipedia_uri = URIRef(f"https://en.wikipedia.org/wiki/{person.wikipedia_id.replace(' ', '_')}")
                g.add((person_node, STG.wikipediaId, wikipedia_uri))

            enriched += 1
            if enriched % 10 == 0:
                print(f"  Enriched {enriched}/{len(person_ids)} persons...")

        except Exception as e:
            print(f"Warning: Could not enrich person {personid}: {e}")
            continue

    print(f"✅ Enriched {enriched} persons with authority identifiers")
    return enriched


def publication_to_staging(g: Graph, pub: HAMPublication, source: str = "ham") -> None:
    """
    Convert a HAM publication record to staging graph triples.

    Args:
        g: RDF graph to add triples to
        pub: HAMPublication instance
        source: Source identifier (default: "ham")
    """
    # Publication node URI
    pub_node = URIRef(f"https://aa.perseus.org/staging/publication/{pub.id}")

    # Type and identifier
    g.add((pub_node, RDF.type, STG.Publication))
    g.add((pub_node, STG.publicationid, Literal(pub.id, datatype=XSD.integer)))
    g.add((pub_node, STG.source, Literal(source)))

    # Title information
    if pub.title:
        g.add((pub_node, STG.publicationTitle, Literal(pub.title)))
    if pub.subtitle:
        g.add((pub_node, STG.publicationSubtitle, Literal(pub.subtitle)))
    if pub.citation:
        g.add((pub_node, STG.publicationCitation, Literal(pub.citation)))

    # Authors
    if pub.authors:
        for author in pub.authors:
            if author:
                g.add((pub_node, STG.publicationAuthor, Literal(author)))

    # Publication details
    if pub.publishyear is not None:
        g.add((pub_node, STG.publicationYear, Literal(pub.publishyear, datatype=XSD.integer)))
    if pub.publisher:
        g.add((pub_node, STG.publisher, Literal(pub.publisher)))

    # Identifiers (ISBN, ISSN, DOI)
    if pub.isbn:
        g.add((pub_node, STG.isbn, Literal(pub.isbn)))
    if pub.issn:
        g.add((pub_node, STG.issn, Literal(pub.issn)))
    if pub.doi:
        # DOI as URI
        doi_uri = URIRef(f"https://doi.org/{pub.doi}")
        g.add((pub_node, STG.doi, doi_uri))

    # URL
    if pub.url:
        g.add((pub_node, STG.publicationURL, URIRef(str(pub.url))))


def cached_objects(cache_dir: Path) -> list[HAMObject]:
    """Every distinct object in the cache, by id. A file is a page of a search or one object; of an object
    cached several times, the version HAM updated last counts."""
    objects: dict[int, HAMObject] = {}
    for path in sorted(cache_dir.glob("*.json")):
        data = json.loads(path.read_bytes())
        for record in data["records"] if "records" in data else [data]:
            obj = HAMObject.model_validate(record)
            known = objects.get(obj.objectid)
            if known is None or (obj.lastupdate and (not known.lastupdate or obj.lastupdate > known.lastupdate)):
                objects[obj.objectid] = obj
    return [objects[i] for i in sorted(objects)]


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Make HAM staging triples from the cached objects. Nothing is fetched: "
        "harvesters/ham_harvester.py fills the cache."
    )
    ap.add_argument("--cache-dir", type=Path, default=Path(os.getenv("OBJ_DIR", "data/ham/objects")))
    ap.add_argument("--limit", type=int, help="Stage only the first objects, for a trial")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument(
        "--enrich-persons",
        action="store_true",
        help="Fetch full person records from the API and add authority IDs (VIAF, ULAN, Wikidata, etc.)",
    )
    args = ap.parse_args()

    whole = args.limit is None and not args.enrich_persons  # persons come from outside the cache
    coin_roles(), coin_people()  # stop here if a table is missing
    with built_from_cache("ham", args.cache_dir, args.out, whole, tables_provenance()):
        objects = cached_objects(args.cache_dir)[:args.limit]
        if not objects:
            raise SystemExit(f"No cached objects in {args.cache_dir}")
        g = Graph()
        g.bind("stg", STG)
        g.bind("exs", EXS)
        for obj in objects:
            object_to_staging(g, obj, source="ham")
        report_unlisted(g)
        report_unlisted_prefixes(g)

        if args.enrich_persons:
            # not in the object cache, whose every record is read as an object
            enrich_persons_with_authorities(g, HAMClient(cache_dir=str(args.cache_dir.parent / "persons")))

        g.serialize(destination=args.out, format="turtle")
    print(f"✅ Wrote {len(objects)} objects and {len(g)} staging triples to {args.out}")


if __name__ == "__main__":
    main()
