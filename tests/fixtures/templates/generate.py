"""Regenerate the template golden files (track-a/template-audit).

Cuts a small staging fixture per source out of the real staging files in
data/staging/ (local-only), then runs every CONSTRUCT template over each
fixture and writes the output as golden Turtle:

  tests/fixtures/templates/<source>/staging.ttl
  tests/fixtures/templates/<source>/golden/<template>.ttl

Run from the repository root:  pdm run python tests/fixtures/templates/generate.py [source ...]
STAGING_DIR names another directory of staging files than data/staging.

A new source gets the N objects with the most distinct predicates in their
closure (ties broken by IRI), so that its fixture exercises as many template
branches as the data allows. An existing fixture keeps its objects, so that the
diff shows what changed in the templates; PATTERNS adds one object for each
pattern of track-a/uncertain-assertions and track-a/coin-rulers.
Do not hand-edit the golden files; regenerate them, and review the diff.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from paa_graph_kb.vocabularies.aat_tables import as_graph

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).parent
TEMPLATES = ROOT / "src/paa_graph_kb/resources/templates"
STAGING = Path(os.getenv("STAGING_DIR", ROOT / "data/staging"))
STG = "https://aa.perseus.org/staging#"
N_OBJECTS = 12

SOURCES = {
    # source: (staging files, object class)
    "ham": (["ham_staging.ttl"], URIRef(STG + "Object")),
    "met": (["met_staging.ttl"], URIRef(STG + "Object")),
    "cleveland": (["cleveland_staging.ttl"], URIRef(STG + "Object")),
    "perseus": (["perseus_objects.ttl", "perseus_images.ttl"], URIRef(STG + "PerseusObject")),
}

PATTERNS = {
    "ham": [287760, 290994, 291676, 291503, 290821,  # School of; ?; Probably school of; Previously; Class of
            181589, 185935, 196798, 180716, 21082, 171089, 74568],  # coins: no role; issuer, portraits; no role (2);
                                                                   # authority; a league; Anonymous Coin
    "met": [246105, 246520, 759968, 250771, 248057, 755833, 704278, 255690, 709990, 719075, 254869],  # examples.ttl; or
    "cleveland": [163448, 540402, 146147, 94974],  # attributed to X or Follower; possibly by; circle of; manner of
}


def closure(g: Graph, root: URIRef, out: Graph) -> set[str]:
    """Copy root and every staging node reachable from it into out; return predicates used."""
    preds: set[str] = set()
    seen: set[URIRef] = set()
    todo = [root]
    while todo:
        node = todo.pop()
        if node in seen:
            continue
        seen.add(node)
        for _, p, o in g.triples((node, None, None)):
            out.add((node, p, o))
            preds.add(str(p))
            if isinstance(o, URIRef) and str(o).startswith("https://aa.perseus.org/staging/"):
                todo.append(o)
    return preds


def choose(g: Graph, obj_class: URIRef, source: str) -> list[URIRef]:
    patterns = [URIRef(f"https://aa.perseus.org/staging/o/{source}:{n}") for n in PATTERNS.get(source, [])]
    current = HERE / source / "staging.ttl"
    if current.exists():
        return sorted({*Graph().parse(current).subjects(RDF.type, obj_class), *patterns})
    scored = sorted((-len(closure(g, s, Graph())), str(s), s) for s in g.subjects(RDF.type, obj_class))
    return [*(s for _, _, s in scored[:N_OBJECTS]), *patterns]


def cut_fixture(g: Graph, objects: list[URIRef], perseus: bool) -> Graph:
    fixture = Graph()
    fixture.bind("stg", STG)
    for s in objects:
        closure(g, s, fixture)
        if perseus:  # template 25 joins object and image on perseusName = imageName
            for name in g.objects(s, URIRef(STG + "perseusName")):
                imgs = sorted(g.subjects(URIRef(STG + "imageName"), name), key=str)
                for img in imgs[:3]:
                    closure(g, img, fixture)
    return fixture


def main() -> None:
    for source, (files, obj_class) in SOURCES.items():
        if sys.argv[1:] and source not in sys.argv[1:]:
            continue
        g = Graph()
        for f in files:
            g.parse(STAGING / f, format="turtle")
        fixture = cut_fixture(g, choose(g, obj_class, source), perseus=(source == "perseus"))
        out = HERE / source
        (out / "golden").mkdir(parents=True, exist_ok=True)
        fixture.serialize(out / "staging.ttl", format="turtle")
        for rq in sorted(TEMPLATES.glob("*.rq")):
            result = (fixture + as_graph(Path(__file__).parent.parent / "aat")).query(rq.read_text()).graph  # the staging fixture plus the AAT tables
            result.bind("crm", "http://www.cidoc-crm.org/cidoc-crm/")
            result.bind("la", "https://linked.art/ns/terms/")
            result.bind("rdfs", "http://www.w3.org/2000/01/rdf-schema#")
            dest = out / "golden" / f"{rq.stem}.ttl"
            if len(result):
                result.serialize(dest, format="turtle")
            elif dest.exists():
                dest.unlink()
        print(f"{source}: {len(fixture)} staging triples", file=sys.stderr)


if __name__ == "__main__":
    main()
