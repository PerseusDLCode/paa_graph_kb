#!/usr/bin/env python3
"""Run SPARQL CONSTRUCT templates over a staging graph to produce Linked Art triples.

Usage:
  python run_constructs.py --staging staging.ttl --out linkedart.ttl [--templates templates] [--no-recursive] [--vocab DIR]

Notes:
  - Discovers all *.rq files in the templates directory (recursively by default), sorted lexically.
  - --vocab: the aat/ directory of a paa_vocabularies checkout holding the AAT tables the templates join on (default:
    PAA_AAT_TABLES). Their hash and the checkout's git commit are printed, so a graph names the table version it
    was built from. The build record beside the output keeps both, and the hash of the staging file.
  - Uses rdflib's SPARQL engine (fine for development). For production, run queries in GraphDB/Jena.
"""

import argparse
from pathlib import Path
from rdflib import Graph

from paa_graph_kb.snapshots import record_path, sha256, write_record
from paa_graph_kb.vocabularies.aat_tables import as_graph, tables_dir, tables_provenance

def discover_templates(templates_dir: Path, recursive: bool = True) -> list[Path]:
    if not templates_dir.exists():
        raise FileNotFoundError(f"Templates directory not found: {templates_dir}")
    glober = templates_dir.rglob if recursive else templates_dir.glob
    files = sorted([p for p in glober("*.rq") if p.is_file()])
    if not files:
        raise FileNotFoundError(f"No .rq files found under: {templates_dir}")
    return files

def run(staging_path: Path, templates_dir: Path, out_path: Path, recursive: bool = True, vocab: Path | None = None) -> None:
    print(f"→ Loading staging graph: {staging_path}")
    record_path(out_path).unlink(missing_ok=True)
    staging_sha256 = sha256(staging_path)
    g_in = Graph()
    g_in.parse(staging_path, format="turtle")
    g_in += as_graph(vocab)
    tables = tables_provenance(vocab)
    print(f"→ AAT tables: {tables_dir(vocab)} ({tables})")

    g_out = Graph()
    g_out.bind("crm", "http://www.cidoc-crm.org/cidoc-crm/")
    g_out.bind("la",  "https://linked.art/ns/terms/")
    g_out.bind("rdfs","http://www.w3.org/2000/01/rdf-schema#")

    files = discover_templates(templates_dir, recursive=recursive)
    print(f"→ Found {len(files)} template(s) under {templates_dir} (recursive={recursive})")

    total_added = 0
    for rq in files:
        try:
            qtxt = rq.read_text(encoding="utf-8")
            res = g_in.query(qtxt)  # rdflib returns a Graph for CONSTRUCT
            assert res.graph is not None
            added = len(res.graph)
            g_out += res.graph
            total_added += added
            print(f"✓ {rq.relative_to(templates_dir)}: +{added} triples")
        except Exception as e:
            print(f"✗ ERROR applying {rq.relative_to(templates_dir)}: {e}")
            raise

    g_out.serialize(destination=out_path, format="turtle")
    write_record(out_path, staging_sha256=staging_sha256, tables=tables)
    print(f"✅ Wrote {len(g_out)} triples to {out_path} (added {total_added} from {len(files)} template(s))")

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--staging", type=Path, required=True, help="Path to staging TTL")
    ap.add_argument("--out", type=Path, required=True, help="Output Turtle path")
    ap.add_argument("--templates", type=Path, default=Path("templates"), help="Directory with .rq files (default: ./templates)")
    ap.add_argument("--no-recursive", action="store_true", help="Disable recursive discovery of .rq files")
    ap.add_argument("--vocab", type=Path, help="Directory of the AAT tables (default: the configured tables)")
    args = ap.parse_args()

    run(args.staging, args.templates, args.out, recursive=(not args.no_recursive), vocab=args.vocab)

if __name__ == "__main__":
    main()
