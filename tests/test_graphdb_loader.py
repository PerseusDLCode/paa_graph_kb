"""Tests for the graph manifest, the IRI check, the replace-only loader and merge_rdf."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from rdflib import Graph, Literal, URIRef

from paa_graph_kb.graphdb.loader import (
    Connection,
    LoadError,
    content_hash,
    load_graph,
    prepare,
    sorted_ntriples,
)
from paa_graph_kb.graphdb.manifest import GraphSpec, load_manifest
from paa_graph_kb.snapshots import built_from_cache, contents_of, note_snapshot
from paa_graph_kb.utils.iri_check import check_iris, iri_problem
from paa_graph_kb.utils.merge_rdf import merge
from paa_graph_kb.utils.rdf_parse import parse_graph

TTL = """@prefix ex: <https://example.org/> .
ex:a ex:p ex:b .
ex:b ex:p "text"@en .
"""

# --- manifest -------------------------------------------------------------------


def test_repository_manifest_is_valid() -> None:
    specs = load_manifest()
    assert "perseus-staging" in specs
    for spec in specs.values():
        assert not spec.iri.startswith("http://aa.perseus.org"), spec.iri  # ours are https
        if spec.iri.startswith("https://aa.perseus.org/graph/"):
            # graph/{layer}/{source}, or the one equivalences graph
            assert re.fullmatch(
                r"https://aa\.perseus\.org/graph/(?:(?:staging|linkedart)/[A-Za-z-]+|equivalences)",
                spec.iri,
            ), spec.iri
    # nothing points at the old name of the Perseus image staging graph
    assert all("graph/images/" not in s.iri for s in specs.values())


def _write_manifest(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "graphs.toml"
    path.write_text(body, encoding="utf-8")
    return path


ENTRY = """
[graphs.{name}]
iri = "{iri}"
file = "data/x.ttl"
build = "x"
layer = "staging"
source = "X"
description = "x"
"""


def test_manifest_rejects_duplicate_iri(tmp_path: Path) -> None:
    body = ENTRY.format(name="a", iri="http://g/1") + ENTRY.format(name="b", iri="http://g/1")
    with pytest.raises(ValueError, match="more than one graph"):
        load_manifest(_write_manifest(tmp_path, body))


def test_manifest_rejects_missing_and_unknown_keys(tmp_path: Path) -> None:
    body = ENTRY.format(name="a", iri="http://g/1").replace('build = "x"\n', "")
    with pytest.raises(ValueError, match="lacks build"):
        load_manifest(_write_manifest(tmp_path, body))
    body = ENTRY.format(name="a", iri="http://g/1") + 'grpah = "typo"\n'
    with pytest.raises(ValueError, match="unknown keys grpah"):
        load_manifest(_write_manifest(tmp_path, body))


# --- IRI check ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("iri", "problem"),
    [
        ("https://aa.perseus.org/id/thing/abc", None),
        ("http://[::1]/path", None),  # brackets are allowed in the host
        ("(not assigned)", "relative IRI"),
        ("file:///Users/x/data/(not%20assigned)", "scheme file:"),
        ("https://images.metmuseum.org/a b.jpg", "forbidden character ' '"),
        ("https://images.metmuseum.org/x[1].jpg", "[ or ] outside the host"),
        ("https://example.org/a|b", "forbidden character '|'"),
    ],
)
def test_iri_problem(iri: str, problem: str | None) -> None:
    assert iri_problem(iri) == problem


def test_check_iris_groups_and_dedupes() -> None:
    terms = [URIRef("x"), URIRef("x"), URIRef("https://ok.org/"), "not an IRI"]
    assert check_iris(terms) == {"relative IRI": ["x"]}


# --- loader ---------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status: int = 204, payload: Any = None, text: str = "") -> None:
        self.status_code, self._payload, self.text = status, payload, text

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeGraphDB:
    """Holds one body per graph; PUT replaces it, GET counts its lines."""

    def __init__(self, put_status: int = 204, count_offset: int = 0) -> None:
        self.graphs: dict[str, bytes] = {}
        self.puts: list[tuple[str, dict[str, Any]]] = []
        self.put_status, self.count_offset = put_status, count_offset

    def put(self, url: str, **kwargs: Any) -> FakeResponse:
        self.puts.append((url, kwargs))
        if self.put_status < 300:
            self.graphs[kwargs["params"]["graph"]] = kwargs["data"].read()
        return FakeResponse(self.put_status, text="nope")

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        iri = re.search(r"GRAPH <([^>]+)>", kwargs["params"]["query"]).group(1)  # type: ignore[union-attr]
        n = len(self.graphs.get(iri, b"").splitlines()) + self.count_offset
        return FakeResponse(200, {"results": {"bindings": [{"n": {"value": str(n)}}]}})


CONN = Connection("http://graphdb", "demo")


def _spec(tmp_path: Path, ttl: str = TTL, **kw: Any) -> GraphSpec:
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "x.ttl").write_text(ttl, encoding="utf-8")
    return GraphSpec(name="x", iri="https://aa.perseus.org/graph/staging/X", file=Path("data/x.ttl"),
                     build="x", layer="staging", source="X", description="x", **kw)


def test_load_replaces_verifies_and_logs(tmp_path: Path) -> None:
    db, log = FakeGraphDB(), tmp_path / "log.jsonl"
    entry = load_graph(_spec(tmp_path), db, CONN, tmp_path, log)
    url, kwargs = db.puts[0]
    assert url == "http://graphdb/repositories/demo/rdf-graphs/service"
    assert kwargs["params"] == {"graph": "https://aa.perseus.org/graph/staging/X"}
    assert kwargs["headers"]["Content-Type"] == "application/n-triples"
    assert entry["triples"] == 2
    assert json.loads(log.read_text().splitlines()[0])["sha256"] == entry["sha256"]


def test_the_log_names_the_harvest_snapshot(tmp_path: Path) -> None:
    cache = tmp_path / "data/met/objects/1.json"
    cache.parent.mkdir(parents=True)
    cache.write_text("{}")
    note_snapshot(tmp_path, "snapshots/met/2023-11-14", contents_of([cache], tmp_path))
    log, spec = tmp_path / "log.jsonl", _spec(tmp_path)
    load_graph(spec, FakeGraphDB(), CONN, tmp_path, log)
    with built_from_cache("met", cache.parent, tmp_path / spec.file):
        pass
    load_graph(spec, FakeGraphDB(), CONN, tmp_path, log)
    without, met = (json.loads(line) for line in log.read_text().splitlines())
    assert without["snapshot"] is None and without["cache_sha256"] is None and without["tables"] is None
    assert met["snapshot"] == "snapshots/met/2023-11-14" and len(met["cache_sha256"]) == 64


def test_loading_twice_leaves_the_same_triples(tmp_path: Path) -> None:
    db, log = FakeGraphDB(), tmp_path / "log.jsonl"
    spec = _spec(tmp_path)
    first = load_graph(spec, db, CONN, tmp_path, log)
    body = db.graphs[spec.iri]
    second = load_graph(spec, db, CONN, tmp_path, log)
    assert db.graphs[spec.iri] == body
    assert first["sha256"] == second["sha256"]
    assert len(log.read_text().splitlines()) == 2


def test_bad_iri_is_not_loaded(tmp_path: Path) -> None:
    db = FakeGraphDB()
    spec = _spec(tmp_path, TTL + "<https://example.org/c> <https://example.org/p> <https://x.org/a[1]> .\n")
    with pytest.raises(LoadError, match="outside the host"):
        load_graph(spec, db, CONN, tmp_path, tmp_path / "log.jsonl")
    assert db.puts == []
    assert not (tmp_path / "log.jsonl").exists()


def test_locked_graph_is_not_loaded(tmp_path: Path) -> None:
    db = FakeGraphDB()
    with pytest.raises(LoadError, match="locked: holds other data"):
        load_graph(_spec(tmp_path, locked="holds other data"), db, CONN, tmp_path, tmp_path / "l")
    assert db.puts == []


def test_a_lock_applies_to_the_repositories_it_names(tmp_path: Path) -> None:
    db, spec = FakeGraphDB(), _spec(tmp_path, locked="holds other data", locked_in=("demo",))
    with pytest.raises(LoadError, match="locked: holds other data"):
        load_graph(spec, db, CONN, tmp_path, tmp_path / "l")
    assert db.puts == []
    load_graph(spec, db, Connection("http://graphdb", "paa_dev"), tmp_path, tmp_path / "l")
    assert len(db.puts) == 1


def test_the_ham_graph_is_locked_in_demo_only() -> None:
    ham = load_manifest()["ham-linkedart"]
    assert ham.is_locked("demo") and not ham.is_locked("paa_dev")


def test_manifest_rejects_a_lock_without_a_reason(tmp_path: Path) -> None:
    body = ENTRY.format(name="a", iri="http://g/1") + 'locked_in = ["demo"]\n'
    with pytest.raises(ValueError, match="needs locked"):
        load_manifest(_write_manifest(tmp_path, body))


def test_shacl_violation_blocks_unless_not_enforced(tmp_path: Path) -> None:
    shapes = tmp_path / "shapes.ttl"
    shapes.write_text(
        """@prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <https://example.org/> .
        ex:S a sh:NodeShape ; sh:targetSubjectsOf ex:p ; sh:property [ sh:path ex:q ; sh:minCount 1 ] .""",
        encoding="utf-8",
    )
    db = FakeGraphDB()
    with pytest.raises(LoadError, match="does not conform"):
        load_graph(_spec(tmp_path, shacl=Path("shapes.ttl")), db, CONN, tmp_path, tmp_path / "l")
    assert db.puts == []
    entry = load_graph(_spec(tmp_path, shacl=Path("shapes.ttl"), shacl_enforce=False),
                       db, CONN, tmp_path, tmp_path / "l")
    assert entry["shacl_violations"] == 2


def test_count_mismatch_is_an_error_and_not_logged(tmp_path: Path) -> None:
    db, log = FakeGraphDB(count_offset=1), tmp_path / "log.jsonl"
    with pytest.raises(LoadError, match="holds 3 triples after the load, the file 2"):
        load_graph(_spec(tmp_path), db, CONN, tmp_path, log)
    assert not log.exists()


def test_failed_put_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(LoadError, match="HTTP 400: nope"):
        load_graph(_spec(tmp_path), FakeGraphDB(put_status=400), CONN, tmp_path, tmp_path / "l")


def test_check_only_does_not_touch_graphdb(tmp_path: Path) -> None:
    db = FakeGraphDB()
    entry = load_graph(_spec(tmp_path), db, CONN, tmp_path, tmp_path / "l", check_only=True)
    assert entry["triples"] == 2 and db.puts == []


@pytest.mark.parametrize("char", ["\x1e", "\x0c", "\x85", "\u2028"])
def test_a_control_character_in_a_text_does_not_split_the_triple(char: str) -> None:
    g = Graph()
    g.add((URIRef("https://example.org/a"), URIRef("https://example.org/p"), Literal(f"N{char}imes")))
    assert len(sorted_ntriples(g)) == 1


def test_hash_ignores_statement_order() -> None:
    a = Graph().parse(data=TTL, format="turtle")
    b = Graph()
    for triple in reversed(sorted(a)):
        b.add(triple)
    assert content_hash(sorted_ntriples(a)) == content_hash(sorted_ntriples(b))


def test_non_canonical_literals_load_unchanged(tmp_path: Path) -> None:
    # pyshacl's validate() resets rdflib.NORMALIZE_LITERALS to True; the load must not depend on it
    import rdflib
    rdflib.NORMALIZE_LITERALS = True
    ttl = (
        '<https://example.org/a> <https://example.org/n> "01"^^<http://www.w3.org/2001/XMLSchema#integer> ;\n'
        '  <https://example.org/b> "true "^^<http://www.w3.org/2001/XMLSchema#boolean> .\n'
    )
    db = FakeGraphDB()
    spec = _spec(tmp_path, ttl)
    load_graph(spec, db, CONN, tmp_path, tmp_path / "log.jsonl")
    body = db.graphs[spec.iri].decode("utf-8")
    assert '"01"^^<http://www.w3.org/2001/XMLSchema#integer>' in body
    assert '"true "^^<http://www.w3.org/2001/XMLSchema#boolean>' in body


def test_hash_is_stable_for_blank_nodes(tmp_path: Path) -> None:
    ttl = '<https://example.org/a> <https://example.org/p> [ <https://example.org/q> "x" ] .\n'
    spec = _spec(tmp_path, ttl)
    one = prepare(spec, tmp_path, tmp_path)
    two = prepare(spec, tmp_path, tmp_path)
    assert one.sha256 == two.sha256


def test_getty_context_comes_from_the_repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_network(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("the Linked Art context was fetched")

    monkeypatch.setattr("rdflib.plugins.shared.jsonld.context.source_to_json", no_network)
    doc = [{
        "@context": "https://static.getty.edu/contexts/linked.art/ns/v1.1.0/linked-art.json",
        "id": "https://example.org/obj/1", "type": "HumanMadeObject", "_label": "x",
    }]
    path = tmp_path / "g.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    graph = parse_graph(path, "json-ld")
    assert (URIRef("https://example.org/obj/1"), None, None) in graph


# --- merge_rdf ------------------------------------------------------------------


def test_merge_takes_the_union(tmp_path: Path) -> None:
    (tmp_path / "a.ttl").write_text(TTL, encoding="utf-8")
    (tmp_path / "b.ttl").write_text(TTL + "<https://example.org/c> <https://example.org/p> 1 .\n",
                                    encoding="utf-8")
    assert merge([tmp_path / "a.ttl", tmp_path / "b.ttl"], tmp_path / "out.ttl") == 3
    assert len(Graph().parse(tmp_path / "out.ttl")) == 3


def test_repository_defaults_to_the_rehearsal_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REPOSITORY", raising=False)
    monkeypatch.setenv("GRAPHDB_BASE", "http://graphdb")
    assert Connection.from_env(tmp_path / "missing_env").repository == "paa_dev"
    monkeypatch.setenv("REPOSITORY", "paa")
    assert Connection.from_env(tmp_path / "missing_env").repository == "paa"
