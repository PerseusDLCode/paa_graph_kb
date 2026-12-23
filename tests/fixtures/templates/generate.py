"""Regenerate the template golden files (track-a/template-audit).

Cuts a small staging fixture per source out of the real staging files in
data/staging/ (local-only), then runs every CONSTRUCT template over each
fixture and writes the output as golden Turtle:

  tests/fixtures/templates/<source>/staging.ttl
  tests/fixtures/templates/<source>/golden/<template>.ttl

Run from the repository root:  pdm run python tests/fixtures/templates/generate.py

Objects are chosen deterministically: the N objects with the most distinct
predicates in their closure (ties broken by IRI), so every source's fixture
exercises as many template branches as the data allows.
Do not hand-edit the golden files; regenerate them, and review the diff.
"""
from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Graph, URIRef
from rdflib.namespace import RDF

from paa_graph_kb.vocabularies.aat_tables import as_graph

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).parent
TEMPLATES = ROOT / "src/paa_graph_kb/resources/templates"
STAGING = ROOT / "data/staging"
STG = "https://aa.perseus.org/staging#"
N_OBJECTS = 12

SOURCES = {
    # source: (staging files, object class)
    "ham": (["ham_staging.ttl"], URIRef(STG + "Object")),
    "met": (["met_staging.ttl"], URIRef(STG + "Object")),
    "cleveland": (["cleveland_staging.ttl"], URIRef(STG + "Object")),
    "perseus": (["perseus_objects.ttl", "perseus_images.ttl"], URIRef(STG + "PerseusObject")),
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


def cut_fixture(g: Graph, obj_class: URIRef, perseus: bool) -> Graph:
    scored = []
    for s in g.subjects(RDF.type, obj_class):
        preds = closure(g, s, Graph())
        scored.append((-len(preds), str(s), s))
    fixture = Graph()
    fixture.bind("stg", STG)
    for _, _, s in sorted(scored)[:N_OBJECTS]:
        closure(g, s, fixture)
        if perseus:  # template 25 joins object and image on perseusName = imageName
            for name in g.objects(s, URIRef(STG + "perseusName")):
                imgs = sorted(g.subjects(URIRef(STG + "imageName"), name), key=str)
                for img in imgs[:3]:
                    closure(g, img, fixture)
    return fixture


def main() -> None:
    for source, (files, obj_class) in SOURCES.items():
        g = Graph()
        for f in files:
            g.parse(STAGING / f, format="turtle")
        fixture = cut_fixture(g, obj_class, perseus=(source == "perseus"))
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
