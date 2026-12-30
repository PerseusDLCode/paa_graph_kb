"""
The graph manifest (graphs.toml): which file each named graph is loaded from.

Scripts and the Makefile get graph IRIs and files from here, never from
literals or graphdb_env (which keeps only the connection settings):

    python -m paa_graph_kb.graphdb.manifest list
    python -m paa_graph_kb.graphdb.manifest iri perseus-staging
    python -m paa_graph_kb.graphdb.manifest file perseus-staging
"""

from __future__ import annotations

import argparse
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

MANIFEST = Path(__file__).with_name("graphs.toml")
LAYERS = ("staging", "linkedart", "equivalences", "ontology")

# File extension -> (rdflib format, media type for the upload)
FORMATS = {
    ".ttl": ("turtle", "text/turtle"),
    ".nt": ("nt", "application/n-triples"),
    ".json": ("json-ld", "application/ld+json"),
    ".jsonld": ("json-ld", "application/ld+json"),
    ".rdf": ("xml", "application/rdf+xml"),
}


@dataclass(frozen=True)
class GraphSpec:
    name: str
    iri: str
    file: Path
    build: str
    layer: str
    source: str
    description: str
    shacl: Path | None = None
    shacl_enforce: bool = True
    locked: str | None = None
    locked_in: tuple[str, ...] | None = None  # None: in every repository

    def is_locked(self, repository: str) -> bool:
        return self.locked is not None and (self.locked_in is None or repository in self.locked_in)

    @property
    def rdf_format(self) -> str:
        return FORMATS[self.file.suffix][0]


def load_manifest(path: Path = MANIFEST) -> dict[str, GraphSpec]:
    """Read and check the manifest: required keys, known layers and formats, unique IRIs."""
    with open(path, "rb") as f:
        data = tomllib.load(f)
    specs: dict[str, GraphSpec] = {}
    for name, entry in data.get("graphs", {}).items():
        missing = {"iri", "file", "build", "layer", "source", "description"} - set(entry)
        if missing:
            raise ValueError(f"{path}: graph {name} lacks {', '.join(sorted(missing))}")
        unknown = set(entry) - set(GraphSpec.__dataclass_fields__)
        if unknown:
            raise ValueError(f"{path}: graph {name} has unknown keys {', '.join(sorted(unknown))}")
        if "locked_in" in entry and "locked" not in entry:
            raise ValueError(f"{path}: graph {name}: locked_in needs locked, the reason")
        if not isinstance(entry.get("locked_in", []), list):
            raise ValueError(f"{path}: graph {name}: locked_in must be a list of repositories")
        if entry["layer"] not in LAYERS:
            raise ValueError(f"{path}: graph {name}: unknown layer {entry['layer']}")
        if Path(entry["file"]).suffix not in FORMATS:
            raise ValueError(f"{path}: graph {name}: no format for {entry['file']}")
        specs[name] = GraphSpec(
            name=name,
            iri=entry["iri"],
            file=Path(entry["file"]),
            build=entry["build"],
            layer=entry["layer"],
            source=entry["source"],
            description=entry["description"],
            shacl=Path(entry["shacl"]) if "shacl" in entry else None,
            shacl_enforce=entry.get("shacl_enforce", True),
            locked=entry.get("locked"),
            locked_in=tuple(entry["locked_in"]) if "locked_in" in entry else None,
        )
    iris = [s.iri for s in specs.values()]
    dupes = {i for i in iris if iris.count(i) > 1}
    if dupes:
        raise ValueError(f"{path}: IRI used by more than one graph: {', '.join(sorted(dupes))}")
    return specs


def main() -> int:
    parser = argparse.ArgumentParser(description="Query the graph manifest")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="name, IRI and file of every graph")
    for cmd in ("iri", "file"):
        sub.add_parser(cmd, help=f"the {cmd} of one graph").add_argument("name")
    args = parser.parse_args()
    specs = load_manifest()
    if args.cmd == "list":
        for s in specs.values():
            where = " in " + ", ".join(s.locked_in) if s.locked_in is not None else ""
            flag = f"  [locked{where}]" if s.locked else ""
            print(f"{s.name:24} {s.iri:55} {s.file}{flag}")
        return 0
    if args.name not in specs:
        print(f"❌ no graph {args.name!r} in {MANIFEST}", file=sys.stderr)
        return 1
    spec = specs[args.name]
    print(spec.iri if args.cmd == "iri" else spec.file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
