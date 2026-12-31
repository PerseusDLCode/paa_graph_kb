"""
Replace a named graph in GraphDB with the contents of its manifest file.

    python -m paa_graph_kb.graphdb.loader load NAME [NAME ...]
    python -m paa_graph_kb.graphdb.loader load --all      # every graph not locked there
    python -m paa_graph_kb.graphdb.loader check NAME ...  # checks only, no load

Decided in docs/forum.org, process/reproducible-graph-builds. For each graph:

1. refuse a graph the manifest marks ``locked`` for this repository;
2. parse the file; stop on any IRI a strict parser rejects
   (utils/iri_check.py) or, if the manifest names shapes, any SHACL
   violation (for a graph with ``shacl_enforce = false``, report and log
   the violations and load anyway);
3. replace the graph with a Graph Store Protocol PUT of the parsed triples
   as N-Triples: one request, no separate DROP, nothing appended;
4. verify that the graph's explicit triple count equals the file's;
5. append a line to the load log: graph, file, SHA-256 of the sorted
   N-Triples, triple count, git commit, time, and the harvest cache the file
   was built from: its snapshot and content hash (snapshots.cache_used).

The load log is JSON Lines at $PAA_LOAD_LOG (default data/graphdb_load_log.jsonl);
make snapshot-push copies it with each build.
Connection settings come from graphdb_env (GRAPHDB_BASE, REPOSITORY), which
the environment overrides. REPOSITORY defaults to paa_dev, the rehearsal store;
loading the store of record (paa) means naming it (process/graphdb-repositories).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import requests  # type: ignore[import-untyped]
from dotenv import dotenv_values
from rdflib import BNode, Graph
from rdflib.compare import to_canonical_graph

from paa_graph_kb.graphdb.manifest import GraphSpec, load_manifest
from paa_graph_kb.snapshots import CACHES, cache_used
from paa_graph_kb.utils.iri_check import check_graph
from paa_graph_kb.utils.rdf_parse import parse_graph

GRAPHDB_ENV = Path(__file__).with_name("graphdb_env")
DEFAULT_REPOSITORY = "paa_dev"
DEFAULT_LOG = Path("data/graphdb_load_log.jsonl")
TIMEOUT = int(os.getenv("LOAD_TIMEOUT", "900"))


class LoadError(RuntimeError):
    """A graph that was not loaded, or did not load as its file says."""


class HttpSession(Protocol):
    def put(self, url: str, *, params: Any = ..., data: Any = ..., headers: Any = ..., timeout: Any = ...) -> requests.Response: ...
    def get(self, url: str, *, params: Any = ..., headers: Any = ..., timeout: Any = ...) -> requests.Response: ...


@dataclass(frozen=True)
class Connection:
    base: str
    repository: str

    @classmethod
    def from_env(cls, env_file: Path = GRAPHDB_ENV) -> Connection:
        values = dotenv_values(env_file) if env_file.exists() else {}
        base = os.getenv("GRAPHDB_BASE") or values.get("GRAPHDB_BASE")
        repo = os.getenv("REPOSITORY") or values.get("REPOSITORY") or DEFAULT_REPOSITORY
        if not base:
            raise LoadError(f"GRAPHDB_BASE must be set (in {env_file} or the environment)")
        return cls(base.rstrip("/"), repo)

    @property
    def repo_url(self) -> str:
        return f"{self.base}/repositories/{self.repository}"


@dataclass(frozen=True)
class Prepared:
    """A file parsed, checked and written out as sorted N-Triples."""

    ntriples: Path
    count: int
    sha256: str
    shacl_violations: int | None = None  # None: not validated


def sorted_ntriples(graph: Graph) -> list[str]:
    """One N-Triples line per triple, sorted (rdflib's output order is not stable)."""
    text = graph.serialize(format="nt", encoding="utf-8").decode("utf-8")
    # not splitlines(): that also splits at control characters inside a literal ("N\x1eimes", HAM)
    return sorted(line for line in text.split("\n") if line.strip())


def content_hash(lines: Iterable[str]) -> str:
    h = hashlib.sha256()
    for line in lines:
        h.update(line.encode("utf-8") + b"\n")
    return h.hexdigest()


def prepare(spec: GraphSpec, root: Path, workdir: Path) -> Prepared:
    """Parse and check the graph's file; raise LoadError on any problem."""
    path = root / spec.file
    if not path.exists():
        raise LoadError(f"{spec.name}: {spec.file} not found (build it with: make {spec.build})")
    graph = parse_graph(path, spec.rdf_format)

    problems = check_graph(graph)
    if problems:
        lines = [f"{spec.name}: IRIs a strict parser rejects, in {spec.file}:"]
        for problem, iris in problems.items():
            lines.append(f"  {problem} ({len(iris)}): " + ", ".join(iris[:5]))
        raise LoadError("\n".join(lines))

    violations = None
    if spec.shacl is not None:
        from pyshacl import validate  # slow import; only when needed

        conforms, _, report = validate(graph, shacl_graph=str(root / spec.shacl), inference="none")
        m = re.search(r"Results \((\d+)\)", str(report))
        violations = 0 if conforms else int(m.group(1)) if m else -1
        if not conforms and spec.shacl_enforce:
            raise LoadError(f"{spec.name}: does not conform to {spec.shacl}:\n{str(report)[:2000]}")

    if any(isinstance(t, BNode) for triple in graph for t in triple):
        graph = to_canonical_graph(graph)  # rdflib relabels blank nodes on every parse
    lines = sorted_ntriples(graph)
    out = workdir / f"{spec.name}.nt"
    out.write_text("".join(line + "\n" for line in lines), encoding="utf-8")
    return Prepared(out, len(lines), content_hash(lines), violations)


def graph_count(session: HttpSession, conn: Connection, iri: str) -> int:
    """Explicit triples in a named graph."""
    query = f"SELECT (COUNT(*) AS ?n) WHERE {{ GRAPH <{iri}> {{ ?s ?p ?o }} }}"
    r = session.get(
        conn.repo_url,
        params={"query": query, "infer": "false"},
        headers={"Accept": "application/sparql-results+json"},
        timeout=TIMEOUT,
    )
    r.raise_for_status()
    return int(r.json()["results"]["bindings"][0]["n"]["value"])


def replace_graph(session: HttpSession, conn: Connection, iri: str, ntriples: Path) -> None:
    """Graph Store Protocol PUT: the graph's contents become the file's."""
    with open(ntriples, "rb") as body:
        r = session.put(
            f"{conn.repo_url}/rdf-graphs/service",
            params={"graph": iri},
            data=body,
            headers={"Content-Type": "application/n-triples"},
            timeout=TIMEOUT,
        )
    if r.status_code not in (200, 201, 204):
        raise LoadError(f"PUT <{iri}> failed: HTTP {r.status_code}: {r.text[:500]}")


def git_commit(root: Path) -> str:
    """HEAD, with +dirty if tracked files have uncommitted changes."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True).stdout.strip()

    head = git("rev-parse", "HEAD") or "unknown"
    return head + ("+dirty" if git("status", "--porcelain", "--untracked-files=no") else "")


def load_graph(spec: GraphSpec, session: HttpSession, conn: Connection, root: Path,
               log: Path, check_only: bool = False) -> dict[str, Any]:
    """Check, replace, verify and log one graph; returns the log entry."""
    if spec.is_locked(conn.repository):
        raise LoadError(f"{spec.name} is locked: {spec.locked}")
    with tempfile.TemporaryDirectory() as tmp:
        prep = prepare(spec, root, Path(tmp))
        snapshot, cache_sha256 = cache_used(spec, root)
        entry: dict[str, Any] = {
            "graph": spec.iri,
            "name": spec.name,
            "file": str(spec.file),
            "sha256": prep.sha256,
            "triples": prep.count,
            "shacl_violations": prep.shacl_violations,
            "commit": git_commit(root),
            "snapshot": snapshot,
            "cache_sha256": cache_sha256,  # of the snapshot's CONTENTS, also if it is not pushed yet
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        if check_only:
            return entry
        replace_graph(session, conn, spec.iri, prep.ntriples)
    loaded = graph_count(session, conn, spec.iri)
    if loaded != prep.count:
        raise LoadError(
            f"{spec.name}: <{spec.iri}> holds {loaded} triples after the load, "
            f"the file {prep.count}; the graph was replaced, check it"
        )
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(description="Load named graphs from their manifest files")
    parser.add_argument("cmd", choices=("load", "check"))
    parser.add_argument("names", nargs="*", help="graph names from graphs.toml")
    parser.add_argument("--all", action="store_true", help="every graph not locked for the repository")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    args = parser.parse_args()
    # rdflib warns for every literal it cannot turn into a Python value
    # (BCE xsd:dateTime); the lexical forms load unchanged.
    logging.getLogger("rdflib.term").setLevel(logging.ERROR)

    specs = load_manifest()
    conn = Connection.from_env() if args.cmd == "load" else Connection("", "")
    if args.all:
        names = [n for n, s in specs.items() if not s.is_locked(conn.repository)]
    else:
        names = args.names
    unknown = [n for n in names if n not in specs]
    if unknown or not names:
        print(f"❌ name graphs from graphs.toml ({', '.join(specs)}) or use --all", file=sys.stderr)
        return 1

    log = Path(os.getenv("PAA_LOAD_LOG", str(DEFAULT_LOG)))
    session = requests.Session()
    failed = 0
    for name in names:
        try:
            e = load_graph(specs[name], session, conn, args.root, log, check_only=args.cmd == "check")
            verb = "checked" if args.cmd == "check" else "loaded into"
            print(f"✅ {name}: {e['triples']:,} triples {verb} <{e['graph']}> ({e['sha256'][:12]})")
            if e["snapshot"]:
                print(f"   from {e['snapshot']}")
            elif e["cache_sha256"]:
                print(f"⚠️  {name}: its harvest cache is not a known snapshot (make snapshot-push)")
            elif specs[name].source.lower() in CACHES:
                print(f"⚠️  {name}: no harvest cache logged: there is none, or it is newer than the file")
            if e["shacl_violations"]:
                print(f"⚠️  {name}: {e['shacl_violations']:,} SHACL violations (not enforced for this graph)")
        except LoadError as err:
            failed += 1
            print(f"❌ {err}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
