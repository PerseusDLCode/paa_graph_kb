"""Statements a museum is not sure of, and the wording around a maker's name (track-a/uncertain-assertions).

The patterns are those of docs/uncertain_assertions/examples.ttl, from the museum's record to the graph.
"""
from __future__ import annotations

import csv
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS

from paa_graph_kb.cli.staging_loader import object_to_staging
from paa_graph_kb.harvesters.attributions import one_name_each, report_unlisted
from paa_graph_kb.harvesters.cleveland_harvester import artwork_to_staging
from paa_graph_kb.harvesters.met_harvester import met_object_to_staging
from paa_graph_kb.models.cleveland.models import ClevelandArtwork
from paa_graph_kb.models.ham.models import HAMObject
from paa_graph_kb.models.met.models import MetObject
from paa_graph_kb.utils import met_staging_from_cache
from paa_graph_kb.vocabularies import aat_tables
from paa_graph_kb.vocabularies.wordings import Reading, concept, corrections, read

ROOT = Path(__file__).parent.parent
TEMPLATES = ROOT / "src/paa_graph_kb/resources/templates"
CRM = Namespace("http://www.cidoc-crm.org/cidoc-crm/")
LA = Namespace("https://linked.art/ns/terms/")
AAT = Namespace("http://vocab.getty.edu/aat/")
P14_1 = CRM["P02_has_range"]
POSSIBLY, PROBABLY = AAT["300435722"], AAT["300435721"]
GREEK, ROMAN, ETRUSCAN, BRONZE = AAT["300386130"], AAT["300020533"], AAT["300020471"], AAT["300010957"]


def build(g: Graph) -> Graph:
    one_name_each(g)
    out = Graph()
    for number in ("01", "03", "16", "17", "26", "30", "32", "33"):
        [template] = TEMPLATES.glob(f"{number}_*.rq")
        result = g.query(template.read_text()).graph
        assert result is not None
        out += result
    return out


def met(**fields: Any) -> Graph:
    g = Graph()
    met_object_to_staging(g, MetObject.model_validate({"objectID": 1, "title": "Thing", **fields}))
    return build(g)


def ham(**fields: Any) -> Graph:
    g = Graph()
    object_to_staging(g, HAMObject.model_validate({"id": 1, "objectid": 1, "title": "Thing", **fields}))
    return build(g)


def cleveland(**fields: Any) -> Graph:
    g = Graph()
    artwork_to_staging(g, ClevelandArtwork.model_validate({"id": 1, "accession_number": "1.1", **fields}))
    return build(g)


def statements(g: Graph) -> set[tuple[Any, Any, Any]]:
    """(property, value, degree) of every doubtful statement"""
    return {(g.value(a, CRM.P177_assigned_property_of_type), g.value(a, CRM.P141_assigned), g.value(a, CRM.P2_has_type))
            for a in g.subjects(RDF.type, CRM.E13_Attribute_Assignment)}


def label(g: Graph, node: Any) -> str:
    return str(g.value(node, RDFS.label))


def makers(g: Graph) -> set[str]:
    """Names of the makers, by either form of the link"""
    return {label(g, o) for p in (CRM.P14_carried_out_by, P14_1) for o in g.objects(None, p)}


def possible_makers(g: Graph) -> set[str]:
    return {label(g, value) for prop, value, _ in statements(g) if prop == CRM.P14_carried_out_by}


def influences(g: Graph) -> set[str]:
    return {label(g, o) for s, o in g.subject_objects(CRM.P15_was_influenced_by) if (s, RDF.type, CRM.E12_Production) in g}


def texts(g: Graph) -> set[str]:
    return {str(o) for o in g.objects(None, CRM.P190_has_symbolic_content)}


def met_maker(before: str, name: str, after: str = "", *others: str, ulan: str = "500008500") -> dict[str, Any]:
    whole = f"{before} {name}".strip()
    page = "http://vocab.getty.edu/page/ulan/"
    return {"artistDisplayName": name, "artistPrefix": before, "artistSuffix": after, "artistRole": "Artist",
            "artistULAN_URL": page + ulan,
            "constituents": [{"constituentID": 1, "role": "Artist", "name": whole, "constituentULAN_URL": page + ulan}] + [
                {"constituentID": n, "role": "Artist", "name": other, "constituentULAN_URL": f"{page}{n}"}
                for n, other in enumerate(others, 2)]}


def ham_maker(prefix: str | None, name: str, role: str = "Artist") -> dict[str, Any]:
    return {"people": [{"personid": 7, "name": name, "prefix": prefix, "role": role,
                        "displayname": f"{prefix} {name}" if prefix else name}]}


# --- culture, material, object type -------------------------------------------------------------------------

@pytest.mark.parametrize("wording, field, certain, doubtful", [
    ("Roman", "culture", ["Roman"], []),
    ("Roman?", "culture", [], ["Roman"]),
    ("Probably Etruscan", "culture", [], ["Etruscan"]),
    ("Greek or Etruscan", "culture", [], ["Greek", "Etruscan"]),
    ("Greek, Attic?", "culture", ["Greek"], []),
    ("Marble, Pentelic ?", "material", ["Marble"], []),
    ("Kylix fragment?", "object type", ["fragment"], ["Kylix"]),
    ("Kylix or skyphos fragment?", "object type", ["fragment"], ["Kylix", "skyphos"]),
    ("Statue of Pan or Melanthios", "object type", ["Statue"], []),
    ("Hellenistic or later", "culture", [], ["Hellenistic"]),
    ("Pentelic (?) marble", "material", ["Marble"], []),  # corrected by hand: doubtful_wordings.csv
])
def test_a_wording_is_split_into_its_certain_and_doubtful_parts(
        wording: str, field: str, certain: list[str], doubtful: list[str]) -> None:
    reading = read(wording, field)
    assert (list(reading.certain), list(reading.doubtful)) == (certain, doubtful)


def test_the_shared_rule_reads_every_wording_as_the_design_did() -> None:
    with open(ROOT / "docs/uncertain_assertions/doubtful_values.csv", newline="", encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f)
                if r["field"] in ("culture", "material", "object type") and r["kind"] != "unknown"]
    assert len(rows) > 500
    for r in rows:
        got = read(r["value"], r["field"])
        assert (" | ".join(got.certain), " | ".join(got.doubtful)) == (r["certain"], r["doubtful"]), r["value"]


@pytest.mark.parametrize("make", [met, ham, lambda culture: cleveland(culture=[culture])])
@pytest.mark.parametrize("culture, plain, doubtful", [
    ("Roman", {ROMAN}, set()),
    ("Roman?", set(), {(ROMAN, POSSIBLY)}),
    ("Probably Etruscan", set(), {(ETRUSCAN, PROBABLY)}),
    ("Greek or Etruscan", set(), {(GREEK, POSSIBLY), (ETRUSCAN, POSSIBLY)}),
    ("Greek, Attic?", {GREEK}, set()),
    ("Greek, South Italian, Apulian", {GREEK}, set()),
    ("Greek or Atlantean", set(), {(GREEK, POSSIBLY)}),  # one side only is in the tables
    ("South Italian", set(), set()),
    ("Graeco-Persian", set(), set()),
])
def test_culture_at_every_museum(make: Callable[..., Graph], culture: str, plain: set, doubtful: set) -> None:
    g = make(culture=culture)
    [obj] = set(g.subjects(RDF.type, CRM["E22_Human-Made_Object"]))
    assert {o for o in g.objects(obj, CRM.P2_has_type)} == plain
    assert statements(g) == {(CRM.P2_has_type, value, degree) for value, degree in doubtful}
    for assignment in g.objects(obj, CRM.P140i_was_attributed_by):
        assert label(g, assignment) == f"Culture: {culture}"  # the whole wording, on each side of a choice
    assert culture in texts(g)


def test_material_and_object_type_in_doubt() -> None:
    g = met(medium="Bronze ?", objectName="Kylix fragment?")
    assert statements(g) == {(CRM.P45_consists_of, BRONZE, POSSIBLY), (CRM.P2_has_type, AAT["300198842"], POSSIBLY)}
    assert not list(g.objects(None, CRM.P45_consists_of))


def test_the_address_of_a_statement_is_the_one_in_the_examples() -> None:
    """A hash of "doubt", the subject, the property and the value; so a rebuild gives the same one."""
    g = Graph()
    met_object_to_staging(g, MetObject.model_validate({"objectID": 1, "culture": "Roman?"}))
    [s] = g.subjects(RDF.type, URIRef("https://aa.perseus.org/staging#Object"))
    g.add((s, URIRef("https://aa.perseus.org/staging#objectIRI"), URIRef("https://hvrd.art/o/288267")))
    examples = Graph().parse(ROOT / "docs/uncertain_assertions/examples.ttl")
    subject = URIRef("https://hvrd.art/o/288267")
    assert set(build(g).objects(subject, CRM.P140i_was_attributed_by)) == set(
        examples.objects(subject, CRM.P140i_was_attributed_by))


def test_no_concept_is_both_certain_and_doubtful() -> None:
    """One field may be sure of what another doubts: the plain link stands alone."""
    g = ham(culture="Greek", worktypes=[{"worktypeid": 1, "worktype": "Kylix?"}, {"worktypeid": 2, "worktype": "Kylix"}])
    assert statements(g) == set()
    assert AAT["300198842"] in set(g.objects(None, CRM.P2_has_type))


@pytest.mark.parametrize("last_year, linked", [(-300, False), (None, False), (1500, True)])
def test_modern_italian_is_never_an_ancient_culture(last_year: int | None, linked: bool, tmp_path: Path,
                                                    monkeypatch: pytest.MonkeyPatch) -> None:
    for table in aat_tables.TABLES:
        (tmp_path / f"{table}.csv").write_text(",".join(aat_tables.COLUMNS) + "\n")
    with open(tmp_path / "cultures.csv", "a") as f:
        f.write("italian,all,300111198,Italian (culture or style),exact,proposed,,,\n")
    monkeypatch.setenv("PAA_AAT_TABLES", str(tmp_path))
    assert (concept("Italian", "cultures", last_year) == AAT + "300111198") is linked


def test_a_correction_may_name_several_certain_terms() -> None:
    assert corrections()["Eastern Mediterranean, Roman"] == Reading(("Roman", "Eastern Mediterranean"), (), "possibly")


def test_ham_objects_without_a_date_range_get_none() -> None:
    def years(begin: int, end: int) -> set[str]:
        g = Graph()
        object_to_staging(g, HAMObject.model_validate({"id": 1, "objectid": 1, "datebegin": begin, "dateend": end}))
        return {str(p).rsplit("#", 1)[1] for p in g.predicates() if "#date" in str(p)}
    assert years(0, 0) == set()
    assert years(0, 100) == {"datebegin", "dateend"}


def test_met_objects_without_a_date_range_get_none() -> None:
    def dates(begin: int, end: int) -> dict[str, str]:
        g = Graph()
        met_object_to_staging(g, MetObject.model_validate({
            "objectID": 1, "objectDate": "late 1st century BCE", "objectBeginDate": begin, "objectEndDate": end}))
        return {str(p).rsplit("#", 1)[1]: str(o) for _, p, o in g if "#date" in str(p)}
    words = {"dated": "late 1st century BCE"}
    assert dates(0, 0) == words
    assert dates(-100, 0) == words | {"datebegin": "-100", "dateend": "0"}
    assert dates(0, 100) == words | {"datebegin": "0", "dateend": "100"}


# --- makers ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("g", [
    pytest.param(lambda: met(**met_maker("Attributed to", "Makron")), id="met"),
    pytest.param(lambda: met(**met_maker("Signed by", "Makron", "as painter")), id="met signed"),
    pytest.param(lambda: met(**met_maker("Attributed to", "Makron", "[DvB]")), id="met, on whose word"),
    pytest.param(lambda: ham(**ham_maker("Attributed to", "Makron")), id="ham"),
    pytest.param(lambda: ham(**ham_maker(None, "Makron")), id="ham no wording"),
    pytest.param(lambda: ham(**ham_maker(None, "Attributed to Makron")), id="ham, wording in the name"),
])
def test_an_attribution_links_the_maker_with_his_role(g: Callable[[], Graph]) -> None:
    graph = g()
    assert makers(graph) == {"Makron"} and not statements(graph)
    assert len(set(graph.objects(None, CRM.P14_carried_out_by))) == 1  # one address
    assert len(list(graph.subjects(RDF.type, CRM.PC14_carried_out_by))) == 1


@pytest.mark.parametrize("g, words", [
    (lambda: met(**met_maker("Attributed to", "Makron", "? [DvB]")), "Attributed to Makron ? [DvB]"),
    (lambda: met(**met_maker("Possibly by", "Makron")), "Possibly by Makron"),
    (lambda: met(**met_maker("Attributed to", "Makron?")), "Attributed to Makron?"),
    (lambda: ham(**ham_maker("?", "Makron")), "? Makron"),
    (lambda: ham(**ham_maker("?", "Makron", "Alternative attribution")), "? Makron"),
    (lambda: cleveland(creators=[{"id": 1, "name": "Makron", "qualifier": "possibly by"}]), "Possibly by Makron"),
])
def test_a_doubtful_maker_has_a_statement_and_no_link(g: Callable[[], Graph], words: str) -> None:
    graph = g()
    assert makers(graph) == set() and possible_makers(graph) == {"Makron"}
    [assignment] = graph.subjects(RDF.type, CRM.E13_Attribute_Assignment)
    [production] = graph.subjects(CRM.P140i_was_attributed_by, assignment)
    assert (production, RDF.type, CRM.E12_Production) in graph  # about the making, not the object
    assert label(graph, assignment) == words and words in texts(graph)


@pytest.mark.parametrize("after, others, possible", [
    ("", ["or Wedding Painter"], {"Makron", "Wedding Painter"}),
    ("or", ["Onesimos"], {"Makron", "Onesimos"}),
    ("? or", ["Brygan"], {"Makron"}),  # an adjective names no one
    ("or the Syriskos Painter", [], {"Makron"}),  # nobody is made out of a suffix
    ("père, 1911 or early 1912.", [], set()),  # a date
])
def test_x_or_y_at_the_met(after: str, others: list[str], possible: set[str]) -> None:
    g = met(**met_maker("Attributed to", "Makron", after, *others))
    assert possible_makers(g) == possible
    assert makers(g) == (set() if possible else {"Makron"})
    if others:
        whole = " ".join(["Attributed to Makron", *filter(None, [after]), *others])
        assert {label(g, a) for a in g.subjects(RDF.type, CRM.E13_Attribute_Assignment)} == {whole}


def test_x_or_follower_at_cleveland_names_one_possible_maker() -> None:
    g = cleveland(creators=[{"id": 1, "name": "Praxiteles", "qualifier": "attributed to"},
                            {"id": 2, "name": "Follower", "qualifier": "or"}])
    assert makers(g) == set() and possible_makers(g) == {"Praxiteles"}
    assert "Follower" not in {str(o) for o in g.objects(None, RDFS.label)}


@pytest.mark.parametrize("g, qualifier", [
    (lambda: met(**met_maker("Attributed to the manner of the", "Makron")), "300404288"),
    (lambda: ham(**ham_maker("Style of", "Makron")), "300404285"),
    (lambda: ham(**ham_maker("After", "Makron")), "300404286"),
    (lambda: met(**met_maker("Copy of work attributed to", "Makron")), "300404286"),
    (lambda: cleveland(creators=[{"id": 1, "name": "Makron", "qualifier": "manner of"}]), "300404288"),
])
def test_another_hand_under_his_influence(g: Callable[[], Graph], qualifier: str) -> None:
    graph = g()
    assert makers(graph) == set() and not statements(graph)
    assert influences(graph) == {"Makron"}
    [production] = graph.subjects(RDF.type, CRM.E12_Production)
    assert set(graph.objects(production, CRM.P2_has_type)) == {AAT[qualifier]}


@pytest.mark.parametrize("g, name, qualifier", [
    (lambda: ham(**ham_maker("School of", "Makron")), "School of Makron", "300404284"),
    (lambda: met(**met_maker("Attributed to the Workshop of the", "Athena Painter")), "Workshop of the Athena Painter",
     "300404274"),
    (lambda: met(**met_maker("Attributed to a follower of", "Makron")), "Followers of Makron", "300404282"),
    (lambda: cleveland(creators=[{"id": 1, "name": "Makron", "qualifier": "circle of"}]), "Circle of Makron", "300404283"),
])
def test_a_group_around_him(g: Callable[[], Graph], name: str, qualifier: str) -> None:
    graph = g()
    assert makers(graph) == {name}
    [group] = graph.objects(None, CRM.P14_carried_out_by)
    assert (group, RDF.type, CRM.E74_Group) in graph and (group, CRM.P2_has_type, AAT[qualifier]) in graph
    formation = graph.value(group, CRM.P95i_was_formed_by)
    assert label(graph, graph.value(formation, CRM.P15_was_influenced_by)) in name
    assert influences(graph) == set()


def test_a_school_in_doubt_is_a_possible_maker() -> None:
    g = ham(**ham_maker("Probably school of", "Euergides"))
    assert makers(g) == set() and possible_makers(g) == {"School of Euergides"}
    assert {degree for *_, degree in statements(g)} == {PROBABLY}


@pytest.mark.parametrize("g, name", [
    (lambda: met(**met_maker("Attributed to a painter of the", "Princeton Group")), "Princeton Group"),
    (lambda: met(**met_maker("Attributed to the Later", "Mannerists")), "Later Mannerists"),
    (lambda: ham(**ham_maker("Group of", "Polygnotos")), "Group of Polygnotos"),
    (lambda: ham(**ham_maker(None, "Group of Polygnotos")), "Group of Polygnotos"),
    (lambda: met(**met_maker("Attributed to the", "Group of the Phineus Painter")), "Group of the Phineus Painter"),
])
def test_a_group_that_is_named(g: Callable[[], Graph], name: str) -> None:
    graph = g()
    assert makers(graph) == {name}
    [group] = set(graph.objects(None, CRM.P14_carried_out_by))
    assert set(graph.objects(group, RDF.type)) == {CRM.E74_Group}


@pytest.mark.parametrize("g", [
    lambda: met(**met_maker("Near the", "Makron")), lambda: met(**met_maker("Attributed as", "Brygan")),
    lambda: met(**met_maker("Assigned to", "Kothons Type B")),
    lambda: met(**met_maker("Restored by", "Pacetti")), lambda: ham(**ham_maker("Related to", "Makron")),
    lambda: ham(**ham_maker("Previously attributed to", "Makron", "Previous attribution")),
    lambda: ham(**ham_maker(None, "Makron", "Previous attribution")),  # never read as "by"
    lambda: met(**met_maker("Reminiscent of", "Makron")),  # not in the table
    lambda: cleveland(creators=[{"id": 1, "name": "Makron", "qualifier": "near the"}]),
])
def test_text_only(g: Callable[[], Graph]) -> None:
    graph = g()
    assert makers(graph) == influences(graph) == set() and not statements(graph)
    assert not set(graph.subjects(RDF.type, CRM.E21_Person))
    assert any("Makron" in t or "Brygan" in t or "Pacetti" in t or "Kothons" in t for t in texts(graph))


def test_a_wording_that_is_not_in_the_table_is_listed(capsys: pytest.CaptureFixture[str]) -> None:
    g = Graph()
    met_object_to_staging(g, MetObject.model_validate({"objectID": 1, **met_maker("Reminiscent of", "Makron")}))
    report_unlisted(g)
    assert "Reminiscent of" in capsys.readouterr().out


def test_one_changed_row_changes_the_graph(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for f in (ROOT / "tests/fixtures/aat").glob("*.csv"):
        text = f.read_text()
        if f.name == "attribution_rules.csv":
            assert "\nnear,before,text,,,,,proposed" in text
            text = text.replace("\nnear,before,text,,,,,proposed",
                                "\nnear,before,influence,,,300404285,style of (attribution qualifier),reviewed")
        (tmp_path / f.name).write_text(text)
    monkeypatch.setenv("PAA_AAT_TABLES", str(tmp_path))
    assert influences(met(**met_maker("Near the", "Makron"))) == {"Makron"}


def test_a_rejected_rule_leaves_the_text_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for f in (ROOT / "tests/fixtures/aat").glob("*.csv"):
        (tmp_path / f.name).write_text(f.read_text().replace(",proposed", ",rejected"))
    monkeypatch.setenv("PAA_AAT_TABLES", str(tmp_path))
    g = met(**met_maker("Attributed to", "Makron"))
    assert makers(g) == set() and "Attributed to Makron" in texts(g)


def test_a_checkout_without_the_rules_stops_with_a_clear_message(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for f in (ROOT / "tests/fixtures/aat").glob("*.csv"):
        if f.name != "attribution_rules.csv":
            (tmp_path / f.name).write_text(f.read_text())
    monkeypatch.setenv("PAA_AAT_TABLES", str(tmp_path))
    aat_tables.tables_version()  # sources without makers' rules (Perseus) still build
    with pytest.raises(RuntimeError, match="No attribution_rules.csv in .*Update it"):
        met(**met_maker("Attributed to", "Makron"))


def test_the_met_build_writes_nothing_without_the_rules(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Its loop goes on after an error in one object, so it would leave out every object that has a maker."""
    (tmp_path / "1.json").write_text('{"objectID": 1, "artistDisplayName": "Makron"}')
    monkeypatch.setenv("PAA_AAT_TABLES", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["x", "--cache-dir", str(tmp_path), "--out", str(tmp_path / "out.ttl")])
    with pytest.raises(RuntimeError, match="No attribution_rules.csv"):
        met_staging_from_cache.main()
    assert not (tmp_path / "out.ttl").exists()


def test_a_persons_name_never_holds_the_wording_of_one_object() -> None:
    g = Graph()
    for n, (before, name, after) in enumerate([
            ("Attributed to", "Makron", ""), ("Attributed to a follower of", "Makron", ""), ("", "Macronian", ""),
            ("Attributed to", "Makron", "?")], 1):
        met_object_to_staging(g, MetObject.model_validate({"objectID": n, **met_maker(before, name, after)}))
    out = build(g)
    [person] = set(out.subjects(RDF.type, CRM.E21_Person))
    assert {str(o) for o in out.objects(person, RDFS.label)} == {"Makron"}
    assert len(set(out.objects(person, LA.equivalent))) == 1


def test_hams_shared_person_node_does_not_carry_one_objects_wording_to_another() -> None:
    g = Graph()
    for n, prefix in enumerate(("After", None), 1):
        object_to_staging(g, HAMObject.model_validate({"id": n, "objectid": n, **ham_maker(prefix, "Phidias")}))
    out = build(g)
    assert len(list(out.subject_objects(CRM.P14_carried_out_by))) == 1  # the second object only
    assert len(list(out.subjects(RDF.type, CRM.PC14_carried_out_by))) == 1
    assert {str(o) for s in out.subjects(RDF.type, CRM.E21_Person) for o in out.objects(s, RDFS.label)} == {"Phidias"}


def test_coin_rulers_are_linked_as_before() -> None:
    g = ham(**ham_maker("Issued by", "Trajan", "Coin Constituent"))
    assert makers(g) == {"Trajan"}


def test_attribution_text_with_other_letters_has_no_language_tag() -> None:
    g = met(**met_maker("Attributed to the", "Painter of Würzburg 487"))
    assert Literal("Attributed to the Painter of Würzburg 487") in set(g.objects(None, CRM.P190_has_symbolic_content))
