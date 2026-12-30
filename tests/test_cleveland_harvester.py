"""Cleveland staging and its templates (track-a/harvest-cleveland)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import RDF

from paa_graph_kb.clients.cleveland_client import ClevelandClient
from paa_graph_kb.harvesters.attributions import is_group
from paa_graph_kb.harvesters.cleveland_harvester import artwork_to_staging
from paa_graph_kb.harvesters.met_harvester import STG
from paa_graph_kb.models.cleveland.models import ClevelandArtwork
from paa_graph_kb.vocabularies.external_iris import cleveland_object_iri

TEMPLATES = Path(__file__).parent.parent / "src/paa_graph_kb/resources/templates"
CRM = Namespace("http://www.cidoc-crm.org/cidoc-crm/")
OBJ = URIRef("https://clevelandart.org/art/1926.549")


@pytest.fixture(autouse=True)
def aat_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PAA_AAT_TABLES", str(Path(__file__).parent / "fixtures/aat"))


def staged(**fields: Any) -> Graph:
    g = Graph()
    artwork_to_staging(g, ClevelandArtwork.model_validate({"id": 1, "accession_number": "1926.549", **fields}))
    return g


def construct(template: str, g: Graph) -> Graph:
    result = g.query((TEMPLATES / template).read_text()).graph
    assert result is not None
    return result


def creator(name: str, qualifier: str | None, id: int = 7) -> dict[str, Any]:
    return {"id": id, "name": name, "description": f"{name} (Greek)", "qualifier": qualifier}


def test_object_iri_is_the_museums_address() -> None:
    assert cleveland_object_iri("1926.549") == str(OBJ)
    assert cleveland_object_iri("1965.24.a") == "https://clevelandart.org/art/1965.24.a"


def test_templates_use_the_museum_iri() -> None:
    g = construct("01_construct_object_core.rq", staged(title="Kylix"))
    assert set(g.subjects(RDF.type, CRM["E22_Human-Made_Object"])) == {OBJ}


@pytest.mark.parametrize("qualifier,linked", [
    ("attributed to", 1), ("signed by", 1), (None, 1), ("manner of", 0), ("near the", 0), ("possibly by", 0),
])
def test_only_direct_attributions_link_but_all_keep_their_text(qualifier: str | None, linked: int) -> None:
    g = construct("30_construct_attributions.rq", staged(creators=[creator("Douris", qualifier)]))
    assert len(list(g.triples((None, CRM.P14_carried_out_by, None)))) == linked
    assert any("Douris (Greek)" in str(o) for o in g.objects(None, CRM.P190_has_symbolic_content))


def test_alternative_makers_link_neither() -> None:
    g = staged(creators=[creator("Praxiteles", "attributed to"), creator("Follower", "or", 8)])
    assert not list(construct("30_construct_attributions.rq", g).objects(None, CRM.P14_carried_out_by))


def test_groups_are_not_persons() -> None:
    assert is_group("Leagros Group") and is_group("Class of Vatican 440") and is_group("Workshop of Athens 894")
    assert not is_group("Painter N, Thiasos Group") and not is_group("Douris")


def test_part_links_to_its_whole() -> None:
    g = construct("31_construct_parts.rq", staged(cover_accession_number="1926.5"))
    assert (OBJ, CRM.P46i_forms_part_of, URIRef("https://clevelandart.org/art/1926.5")) in g


def test_beazley_number_and_plain_text() -> None:
    g = staged(citations=[{"page_number": "BAPD 206434"}, {"page_number": "p. 12"}, {"page_number": None}],
               description="Two <em>komasts</em> &amp; a dog")
    assert [str(o) for o in g.objects(None, STG.standardreferencenumber)] == ["Beazley Archive Database #206434"]
    assert [str(o) for o in g.objects(None, STG.description)] == ["Two komasts & a dog"]


@pytest.mark.parametrize("term,linked", [
    ("Greek or South Italian", 0), ("Italy, Roman (?)", 0), ("possibly Hungary", 0), ("Greek, Corinthian", 1)])
def test_doubtful_cultures_get_no_plain_link(term: str, linked: int) -> None:
    assert len(list(staged(culture=[term]).objects(None, STG.cultureAAT))) == linked


def test_client_reads_all_pages_and_rejects_a_short_answer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = ClevelandClient(cache_dir=str(tmp_path))
    rows = [{"id": n, "accession_number": f"1900.{n}"} for n in range(3)]
    monkeypatch.setattr(client, "_request", lambda url, params: {
        "info": {"total": 3}, "data": rows[params["skip"]:params["skip"] + 2]})
    assert [a.id for a in client.artworks()] == [0, 1, 2]
    monkeypatch.setattr(client, "_request", lambda url, params: {
        "info": {"total": 4}, "data": rows[params["skip"]:]})
    with pytest.raises(RuntimeError, match="3 records received, 4 expected"):
        client.artworks()


@pytest.mark.parametrize("culture,kind,linked", [
    ("Greek", "Sculpture", 1), ("Greek", "Forgery", 0),
    ("Greek, style of 2nd Century", "Sculpture", 0), ("Greek forgery", "Jewelry", 0),
])
def test_no_culture_link_for_forgeries_and_style_of(culture: str, kind: str, linked: int) -> None:
    assert len(list(staged(culture=[culture], type=kind).objects(None, STG.cultureAAT))) == linked


def test_no_staged_culture_or_medium_is_missing_from_its_object() -> None:
    g = Graph().parse(Path(__file__).parent / "fixtures/templates/cleveland/staging.ttl", format="turtle")
    out = construct("32_construct_culture_material_statements.rq", g)
    checked = 0
    for prop in (STG.culture, STG.material):
        for s, text in g.subject_objects(prop):
            obj = g.value(s, STG.objectIRI)
            assert text in [t for note in out.objects(obj, CRM.P67i_is_referred_to_by)
                            for t in out.objects(note, CRM.P190_has_symbolic_content)]
            checked += 1
    assert checked
