"""People on HAM's coins: a role only where HAM states one, and no makers (track-a/coin-rulers).

The people are those of the objects named, as HAM gives them.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from rdflib import Graph, Namespace, URIRef
from rdflib.namespace import RDF, RDFS

from paa_graph_kb.cli import staging_loader
from paa_graph_kb.cli.staging_loader import object_to_staging, report_unlisted_prefixes
from paa_graph_kb.models.ham.models import HAMObject
from paa_graph_kb.vocabularies import aat_tables
from paa_graph_kb.vocabularies.aat_tables import AAT, as_graph

ROOT = Path(__file__).parent.parent
AAT_FIXTURE = ROOT / "tests/fixtures/aat"
CRM = Namespace("http://www.cidoc-crm.org/cidoc-crm/")
LA = Namespace("https://linked.art/ns/terms/")
TIBERIUS, AUGUSTUS = (19546, None, "Tiberius"), (19549, None, "Augustus")
BRUTUS_COIN = [(52081, "Moneyer:", "Brutus"), (53987, "Portrait of", "L. Junius Brutus"),
               (53986, "Portrait of", "C. Servilius Ahala")]

Entry = tuple[int, str | None, str]


def staged(*objects: list[Entry], role: str = "Coin Constituent") -> Graph:
    g = Graph()
    for n, people in enumerate(objects, 1):
        object_to_staging(g, HAMObject.model_validate({"id": n, "objectid": n, "title": f"Coin {n}", "people": [
            {"personid": i, "prefix": prefix, "name": name, "role": role,
             "displayname": f"{prefix or ''} {name}".strip()} for i, prefix, name in people]}))
    return g


def coins(*objects: list[Entry], role: str = "Coin Constituent") -> Graph:
    g, out = staged(*objects, role=role) + as_graph(), Graph()
    for number in ("01", "16", "17", "30", "33", "34"):
        [template] = (ROOT / "src/paa_graph_kb/resources/templates").glob(f"{number}_*.rq")
        result = g.query(template.read_text()).graph
        assert result is not None
        out += result
    return out


def name(g: Graph, node: Any) -> str:
    return str(g.value(node, RDFS.label))


def texts(g: Graph) -> dict[str, set[str]]:
    """HAM's words -> the names of those they refer to"""
    return {str(g.value(t, CRM.P190_has_symbolic_content)): {name(g, p) for p in g.objects(t, CRM.P67_refers_to)}
            for t in g.objects(None, CRM.P67i_is_referred_to_by)}


def roles(g: Graph) -> set[tuple[str, str]]:
    """(name, role), from the issues and the portraits"""
    found = {(name(g, g.value(a, CRM.P02_has_range)), name(g, g.value(a, CRM["P14.1_in_the_role_of"])))
             for a in g.subjects(RDF.type, CRM.PC14_carried_out_by)}
    return found | {(name(g, p), name(g, g.value(v, CRM.P2_has_type))) for v, p in g.subject_objects(CRM.P138_represents)}


def no_makers(g: Graph) -> bool:
    productions = set(g.subjects(RDF.type, CRM.E12_Production))
    return not productions & {*g.subjects(CRM.P14_carried_out_by), *g.objects(None, CRM.P01_has_domain)}


def test_people_without_a_prefix_are_named_and_no_more() -> None:  # 181589
    g = coins([TIBERIUS, AUGUSTUS])
    assert texts(g) == {"Coin Constituent: Tiberius": {"Tiberius"}, "Coin Constituent: Augustus": {"Augustus"}}
    assert no_makers(g) and roles(g) == set()


def test_a_moneyer_and_two_portraits() -> None:  # 185935
    g = coins(BRUTUS_COIN)
    assert roles(g) == {("Brutus", "issuer"), ("L. Junius Brutus", "portrait"), ("C. Servilius Ahala", "portrait")}
    assert "Coin Constituent: Moneyer: Brutus" in texts(g) and no_makers(g)
    [(production, issue)] = g.subject_objects(CRM.P17_was_motivated_by)
    assert (production, RDF.type, CRM.E12_Production) in g and name(g, issue) == "Issue of Coin 1"
    assert {name(g, p) for p in g.objects(issue, CRM.P14_carried_out_by)} == {"Brutus"}
    [coin] = g.objects(production, CRM.P108_has_produced)
    assert len(set(g.objects(coin, CRM.P65_shows_visual_item))) == 2  # one image for each


def test_the_authority_and_the_issuer_share_the_issue() -> None:
    g = coins([(1, "Struck under", "Vespasian"), (2, "Moneyer:", "Safra")])
    assert roles(g) == {("Vespasian", "authority"), ("Safra", "issuer")}
    assert len(set(g.subjects(RDF.type, CRM.E7_Activity))) == 1


def test_the_role_types_have_their_getty_concept_and_nomismas_definition() -> None:
    g = coins([*BRUTUS_COIN, (1, "Struck under", "Vespasian")])
    for role, concept, term in (("issuer", "300205361", "hasIssuer"), ("authority", "300458734", "hasAuthority"),
                                ("portrait", "300015637", "hasPortrait")):
        [node] = [t for t in g.subjects(RDF.type, CRM.E55_Type) if name(g, t) == role]
        assert set(g.objects(node, LA.equivalent)) == {URIRef(AAT + concept)}
        assert term in str(g.value(node, CRM.P3_has_note))


@pytest.mark.parametrize("prefix", ["In the name of", "After a denarius of", "Issued by", "Ruler: ?"])  # 196798, 180716
def test_other_prefixes_give_no_role(prefix: str) -> None:
    g = coins([(20470, prefix, "Marc Antony")])
    assert texts(g) == {f"Coin Constituent: {prefix} Marc Antony": {"Marc Antony"}}
    assert no_makers(g) and roles(g) == set()


def test_a_role_does_not_travel_to_the_persons_other_coins() -> None:
    g = coins([(52081, "Moneyer:", "Brutus")], [(52081, None, "Brutus")])
    assert len(set(g.subjects(RDF.type, CRM["E22_Human-Made_Object"]))) == 2
    assert len(set(g.subjects(RDF.type, CRM.E7_Activity))) == 1
    assert len(set(g.subjects(RDF.type, CRM.E21_Person))) == 1


def test_two_prefixes_of_one_person_stay_apart_and_equal_entries_are_one() -> None:
    g = coins([(1, "Moneyer:", "Safra"), (1, "Portrait of", "Safra")], [(20285, None, "Aetolian League")] * 2)
    assert roles(g) == {("Safra", "issuer"), ("Safra", "portrait")}
    assert len(texts(g)) == 3


def test_a_group_is_a_group() -> None:
    g = coins([(20285, None, "Aetolian League"), (19546, None, "Tiberius")])
    assert {name(g, p) for p in g.subjects(RDF.type, CRM.E74_Group)} == {"Aetolian League"}
    assert {name(g, p) for p in g.subjects(RDF.type, CRM.E21_Person)} == {"Tiberius"}


@pytest.mark.parametrize("entry", [(25306, "Issued by", "Anonymous Coin"), (20613, None, "Philip I and II")])
def test_nobody_and_several_are_text_only(entry: Entry) -> None:
    g = coins([entry])
    [(text, named)] = texts(g).items()
    assert entry[2] in text and named == set()
    assert not set(g.subjects(RDF.type, CRM.E21_Person)) | set(g.subjects(RDF.type, CRM.E74_Group))


def test_an_overseer_stays_as_before() -> None:
    g = coins([(5, None, "Aurelius")], role="Overseer")
    assert {name(g, p) for p in g.objects(None, CRM.P14_carried_out_by)} == {"Aurelius"} and texts(g) == {}


def test_an_unknown_prefix_is_listed(capsys: pytest.CaptureFixture[str]) -> None:
    report_unlisted_prefixes(staged([(1, "Countermarked by", "Nero"), (2, "Issued by", "Nero")]))
    out = capsys.readouterr().out
    assert "Countermarked by" in out and "Issued by" not in out


@pytest.mark.parametrize("table", [aat_tables.COIN_ROLES, aat_tables.COIN_PEOPLE])
def test_a_table_changes_the_version_and_the_build_stops_without_it(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, table: str) -> None:
    tables = shutil.copytree(AAT_FIXTURE, tmp_path / "aat")
    monkeypatch.setenv("PAA_AAT_TABLES", str(tables))
    before = aat_tables.tables_version()
    (tables / table).write_text((tables / table).read_text() + "x,x,,,,\n")
    assert aat_tables.tables_version() != before
    (tables / table).unlink()
    aat_tables.tables_version()  # sources without coins still build
    monkeypatch.setattr("sys.argv", ["x", "--cache-dir", str(tmp_path), "--out", str(tmp_path / "out.ttl")])
    with pytest.raises(RuntimeError, match=f"No {table} in .*Update it"):
        staging_loader.main()
    assert not (tmp_path / "out.ttl").exists()


def test_a_rejected_row_gives_no_role_and_no_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tables = shutil.copytree(AAT_FIXTURE, tmp_path / "aat")
    for table in (aat_tables.COIN_ROLES, aat_tables.COIN_PEOPLE):
        (tables / table).write_text((tables / table).read_text().replace(",proposed,", ",rejected,"))
    monkeypatch.setenv("PAA_AAT_TABLES", str(tables))
    g = coins([(52081, "Moneyer:", "Brutus"), (20285, None, "Aetolian League")])
    assert roles(g) == set() and not set(g.subjects(RDF.type, CRM.E74_Group))
