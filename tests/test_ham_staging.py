"""HAM: the harvest fills a cache, and staging is made from that cache alone (track-a/harvest-ham-ancient)."""
from __future__ import annotations

import json
import sys

import pytest
from pydantic import ValidationError
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF

from paa_graph_kb.cli import staging_loader
from paa_graph_kb.cli.staging_loader import EXS, STG
from paa_graph_kb.clients.ham_client import HAMClient
from paa_graph_kb.harvesters.ham_harvester import harvest
from paa_graph_kb.snapshots import cache_hash, read_record, record_path
from paa_graph_kb.vocabularies.wordings import concept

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


def test_text_that_a_language_model_wrote_for_ham_is_never_staged(tmp_path, monkeypatch):
    written = {"summaries": [{"text": "MODEL a", "method": "ai-synthesis"}],
               "discoveryhooks": [{"text": "MODEL b", "type": "concrete"}],
               "discoveryhookssemantic": {"concrete": "MODEL c"}}
    g = stage(tmp_path, monkeypatch, one=record(1, "Coin") | written)
    assert (EXS["o/ham:1"], STG.title, Literal("Coin", lang="en")) in g
    assert not [o for o in g.objects() if "MODEL" in str(o)]


def test_the_image_address_is_the_iiif_service_where_ham_names_no_other(tmp_path, monkeypatch):
    address, old_service = "https://nrs.harvard.edu/urn-3:HUAM:1_dynmc", "https://ids.lib.harvard.edu/ids/iiif/2"
    g = stage(tmp_path, monkeypatch, one=record(1) | {"images": [
        {"imageid": 1, "baseimageurl": address},
        {"imageid": 2, "baseimageurl": address, "iiifbaseuri": old_service},
        {"imageid": 3}]})
    services = {str(s).rsplit("/", 1)[1]: o for s, o in g.subject_objects(STG.iiifBaseURI)}
    assert services == {"1": URIRef(address), "2": URIRef(old_service)}


@pytest.mark.parametrize("field, term, link", [
    ("culture", "Greek", "cultureAAT"), ("culture", "Indo-Greek", None), ("culture", "Greek or Etruscan", None),
    ("medium", "Marble", "materialAAT"), ("medium", "Electrotype of marble original", None)])
def test_a_term_the_tables_would_link_wrongly_stays_text(tmp_path, monkeypatch, field, term, link):
    g = stage(tmp_path, monkeypatch, one=record(1) | {field: term})
    links = {p for p in g.predicates(EXS["o/ham:1"]) if p in (STG.cultureAAT, STG.materialAAT)}
    assert links == ({STG[link]} if link else set())
    assert Literal(term, lang="en") in set(g.objects(EXS["o/ham:1"]))


@pytest.mark.parametrize("term", ["South Italian", "Graeco-Persian", "Greco-Roman", "Graeco-Roman", "Indo-Greek"])
def test_terms_the_museums_share_a_refusal_for(term):
    assert concept(term, "cultures", latest=1900) is None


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
            vectors = {"embeddings": {"image": {"vector": [0.5]}}, "_inference_fields": {"x": 1}}
            return {"info": info, "records": [record(i) | vectors for i in pages[self.n - 1]]}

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


def test_the_search_vectors_are_not_cached_and_the_rest_is(client, monkeypatch):
    serve(client, monkeypatch, [1, 2], total=2)
    harvest(client)
    [page] = [json.loads(f.read_text()) for f in client.cache_dir.glob("*.json")]
    assert page["records"] == [record(1), record(2)]
    client._write_cache("one", record(3) | {"embeddings": {}, "_inference_fields": {}})
    assert json.loads((client.cache_dir / "one.json").read_text()) == record(3)


@pytest.mark.parametrize("pages", [([1, 2], [3]), ([1, 2], [2, 3])])  # one missing; one repeated, one missing
def test_a_harvest_that_does_not_match_the_count_fails(client, monkeypatch, pages):
    serve(client, monkeypatch, *pages, total=4)
    with pytest.raises(ValueError):
        harvest(client)


def test_a_trial_with_a_limit_leaves_no_build_record(tmp_path, monkeypatch):
    stage(tmp_path, monkeypatch, page={"info": {}, "records": [record(1), record(2)]})
    built = tmp_path / "staging.ttl"
    assert read_record(built)["cache_sha256"] == cache_hash("ham", tmp_path / "objects")
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--limit", "1"])
    staging_loader.main()
    assert not record_path(built).exists()
