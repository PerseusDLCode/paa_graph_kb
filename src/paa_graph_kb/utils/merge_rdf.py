"""
Merge RDF files into one Turtle file, so every named graph has one source file.

    python -m paa_graph_kb.utils.merge_rdf --out OUT.ttl IN1 IN2 ...

Used for the equivalences graph (one links file per collection) and the
ontology graph (CIDOC-CRM and its companions); see graphdb/graphs.toml.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from rdflib import Graph

from paa_graph_kb.graphdb.manifest import FORMATS
from paa_graph_kb.utils.rdf_parse import parse_graph


def merge(inputs: list[Path], out: Path) -> int:
    """Write the union of ``inputs`` to ``out``; returns the triple count."""
    graph = Graph()
    for path in inputs:
        graph += parse_graph(path, FORMATS[path.suffix][0])
    out.parent.mkdir(parents=True, exist_ok=True)
    graph.serialize(out, format="turtle")
    return len(graph)


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge RDF files into one Turtle file")
    parser.add_argument("inputs", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    n = merge(args.inputs, args.out)
    print(f"✅ wrote {n} triples from {len(args.inputs)} files to {args.out}")


if __name__ == "__main__":
    main()
