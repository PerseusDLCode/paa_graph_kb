"""HAM: the harvest fills a cache, and staging is made from that cache alone (track-a/harvest-ham-ancient)."""
from __future__ import annotations

import json
import sys

import pytest
from pydantic import ValidationError
from rdflib import Graph, Literal
from rdflib.namespace import RDF

from paa_graph_kb.cli import staging_loader
from paa_graph_kb.cli.staging_loader import EXS, STG
from paa_graph_kb.clients.ham_client import HAMClient
from paa_graph_kb.harvesters.ham_harvester import harvest

BASE = "https://api.example.org"


def record(objectid: int, title: str = "Coin", lastupdate: str = "2026-01-01T04:00:00-05:00") -> dict:
    return {"id": objectid, "objectid": objectid, "title": title, "lastupdate": lastupdate}


def stage(tmp_path, monkeypatch, **files) -> Graph:
    """Staging made by the command from these cache files, with the network cut off."""
    cache = tmp_path / "objects"
    cache.mkdir()
    for name, data in files.items():
        (cache / f"{name}.json").write_text(json.dumps(data))
    monkeypatch.setattr("requests.Session.request", lambda *a, **k: pytest.fail("a request to the API"))
    out = tmp_path / "staging.ttl"
    monkeypatch.setattr(sys, "argv", ["staging_loader", "--cache-dir", str(cache), "--out", str(out)])
    staging_loader.main()
    return Graph().parse(out)


def test_an_object_cached_by_itself_is_staged(tmp_path, monkeypatch):
    g = stage(tmp_path, monkeypatch, page={"info": {}, "records": [record(1), record(2)]}, alone=record(3))
    assert set(g.subjects(RDF.type, STG.Object)) == {EXS[f"o/ham:{n}"] for n in (1, 2, 3)}


@pytest.mark.parametrize("names", [("a", "b"), ("b", "a")])
def test_an_object_cached_twice_is_staged_once_as_last_updated(tmp_path, monkeypatch, names):
    old, new = names
    g = stage(tmp_path, monkeypatch, **{
        old: {"info": {}, "records": [record(1, "Old title")]},
        new: record(1, "New title", "2026-02-01T04:00:00-05:00")})
    assert list(g.objects(EXS["o/ham:1"], STG.title)) == [Literal("New title", lang="en")]


def test_there_is_no_limit_by_default(tmp_path, monkeypatch):
    g = stage(tmp_path, monkeypatch, page={"info": {}, "records": [record(n) for n in range(250)]})
    assert len(set(g.subjects(RDF.type, STG.Object))) == 250


def test_a_record_that_cannot_be_read_stops_the_build(tmp_path, monkeypatch):
    with pytest.raises(ValidationError):
        stage(tmp_path, monkeypatch, page={"info": {}, "records": [{"id": 1, "title": "No objectid"}]})


# --- the harvest ----------------------------------------------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch) -> HAMClient:
    monkeypatch.setenv("HAM_API_BASE", BASE)
    monkeypatch.setenv("HAM_APIKEY", "SECRET")
    return HAMClient(cache_dir=str(tmp_path / "cache"))


def serve(client: HAMClient, monkeypatch, *pages: list[int], total: int) -> list[str]:
    """Answer with these pages of object ids, as HAM does, the key in the links. Returns the addresses asked for."""
    asked: list[str] = []

    class Response:
        status_code = 200

        def __init__(self, n: int) -> None:
            self.n = n

        def raise_for_status(self) -> None: ...

        def json(self) -> dict:
            link = f"{BASE}/object?q=x%3A%22A+%26+B%22&apikey=SECRET&page="
            info = {"page": self.n, "pages": len(pages), "totalrecords": total}
            if self.n < len(pages):
                info["next"] = f"{link}{self.n + 1}"
            if self.n > 1:
                info["prev"] = f"{link}{self.n - 1}"
            return {"info": info, "records": [record(i) for i in pages[self.n - 1]]}

    def get(url: str, **_: object) -> Response:
        asked.append(url)
        return Response(int(url.rsplit("page=", 1)[1]) if "page=" in url else 1)

    monkeypatch.setattr(client.session, "get", get)
    return asked


def test_the_key_is_sent_but_not_cached_and_a_rerun_asks_nothing(client, monkeypatch):
    asked = serve(client, monkeypatch, [1, 2], [3, 4], [5], total=5)
    assert harvest(client) == 5
    assert len(asked) == 3 and all(url.count("apikey=SECRET") == 1 for url in asked)
    cached = [f.read_text() for f in client.cache_dir.glob("*.json")]
    assert len(cached) == 3 and not any("SECRET" in text or "apikey" in text for text in cached)
    assert harvest(client) == 5
    assert len(asked) == 3


@pytest.mark.parametrize("pages", [([1, 2], [3]), ([1, 2], [2, 3])])  # one missing; one repeated, one missing
def test_a_harvest_that_does_not_match_the_count_fails(client, monkeypatch, pages):
    serve(client, monkeypatch, *pages, total=4)
    with pytest.raises(ValueError):
        harvest(client)
