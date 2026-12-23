"""The Perseus match table (track-a/perseus-match-table): rules, decisions, and the committed table."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from paa_graph_kb.cli.perseus_match_table import (
    COLUMNS,
    DECISION_COLUMNS,
    Museum,
    MuseumObject,
    build_rows,
    by_old_id,
    read_csv,
    split_parts,
    write_table,
)

HARVARD, CLEVELAND = "Cambridge, Harvard University Art Museums", "Cleveland Museum of Art"
MET, DEWING = "New York, Metropolitan Museum of Art", "Arthur S. Dewing Collection"
TABLE = Path(__file__).parent.parent / "matches"

MUSEUMS = {
    "ham": Museum([
        MuseumObject("ham:1", "1925.30.39.A-B"),
        MuseumObject("ham:2", "1925.30.129", beazley=frozenset({"205253"})),
        MuseumObject("ham:2", "1925.30.129", beazley=frozenset({"205253"})),  # cached twice
        MuseumObject("ham:3", "1.1965.10", weight=Decimal("5.78")),
        MuseumObject("ham:4", "1950.1.B"),
    ]),
    "met": Museum([MuseumObject("met:1", "11.185a–c, f, g"), MuseumObject("met:2", "11.185d, x")]),
    "getty": Museum([]),
    "cleveland": Museum([
        MuseumObject("cma:1", "1926.549"),
        MuseumObject("cma:2", "1915.718", ("508.1915",)),
        MuseumObject("cma:3", "1915.533"),
        MuseumObject("cma:4", "1915.533.d", ("15.533d & e",)),
        MuseumObject("cma:5", "1915.533.f"),
    ]),
}


def rows(*records: dict, decisions: dict | None = None, series: str = "2026.01") -> list[dict[str, str]]:
    full = [{"id": f"aa_{n}", "type": "Vase", **r} for n, r in enumerate(records, start=1)]
    register = [{"id": f"Perseus:artifact:{series}.{n:04d}", "type": r["type"], "name": r["name"], "old_id": r["id"]}
                for n, r in enumerate(full, start=1)]
    return build_rows(register, full, MUSEUMS, decisions or {}, {})


def decision(**changes: str) -> dict[str, dict[str, str]]:
    row = {"old_id": "aa_1", "name": "New York 11.185", "id_case": "museum-record",
           "target": "met:1", "object_status": "", "reason": "It is the stele", "decided_by": "A Person",
           "date": "2026-12-23"} | changes
    return {row["old_id"]: row}


@pytest.mark.parametrize("number, expected", [
    ("1925.30.39.A-B", ("1925.30.39", "ab")),
    ("09.221.40a, b", ("09.221.40", "ab")),
    ("11.185a–d, f, g, x", ("11.185", "abcdfgx")),
    ("15.533d & e", ("15.533", "de")),
    ("1983.101.2, .3", ("1983.101.2,.3", "")),
])
def test_split_parts(number, expected):
    assert split_parts(number) == (expected[0], frozenset(expected[1]))


@pytest.mark.parametrize("name, holder, target, basis", [
    ("Harvard 1925.30.129", HARVARD, "ham:2", "accession number"),
    ("Harvard 1925.30.39", HARVARD, "ham:1", "accession number without part letters"),
    ("Cleveland 26.549", CLEVELAND, "cma:1", "accession number"),
    ("Cleveland 508.15", CLEVELAND, "cma:2", "former number 508.1915"),
    ("Cleveland 15.533F", CLEVELAND, "cma:5", "accession number and part letters"),
    ("Cleveland 15.533D-E", CLEVELAND, "cma:4", "former number 15.533d & e"),
])
def test_one_candidate_matches_automatically(name, holder, target, basis):
    [row] = rows({"name": name, "collection": holder})
    assert (row["target"], row["basis"]) == (target, basis)
    assert (row["match_status"], row["id_case"], row["object_status"]) == ("automatic", "museum-record", "")


def assert_in_review(row: dict[str, str]) -> None:
    """In review, and still with an object to hang the commentary on."""
    assert (row["match_status"], row["id_case"], row["object_status"]) == ("review", "paap-id", "provisional")
    assert row["target"] == "https://aa.perseus.org/id/object/" + row["id"].removeprefix("Perseus:artifact:")


def test_several_candidates_go_to_review():
    [row] = rows({"name": "New York 11.185", "collection": MET})
    assert_in_review(row)
    assert row["candidates"] == "11.185a–c, f, g met:1 | 11.185d, x met:2"


def test_different_part_letters_go_to_review():
    [row] = rows({"name": "Harvard 1950.1A", "collection": HARVARD})
    assert_in_review(row)


def test_no_number_at_a_harvested_museum_goes_to_review():
    [row] = rows({"name": "Harvard 9.1988", "collection": HARVARD})
    assert_in_review(row)


@pytest.mark.parametrize("number, check", [("205253", "agrees"), (None, "not in both"), ("999", "contradicts")])
def test_beazley_number_confirms_or_contradicts(number, check):
    [row] = rows({"name": "Harvard 1925.30.129", "collection": HARVARD, "beazley_number": number})
    assert row["beazley_check"] == check
    if check == "contradicts":
        assert_in_review(row)
        assert row["candidates"] == "1925.30.129 ham:2"
    else:
        assert row["target"] == "ham:2"


@pytest.mark.parametrize("weight, automatic", [("5.80 g.", True), ("5.12", False), ("0", False)])
def test_dewing_coin_needs_its_weight(weight, automatic):
    [row] = rows({"name": "Dewing 10", "type": "Coin", "collection": DEWING, "actual_weight": weight})
    if automatic:
        assert row["target"] == "ham:3"
    else:
        assert_in_review(row)


def test_one_beazley_number_on_two_records():
    munich = {"collection": "Munich, Antikensammlungen", "beazley_number": "213476", "shape": "Stamnos"}
    boston = {"collection": "Museum of Fine Arts, Boston", "beazley_number": "206804"}
    a, b, c, d = rows({"name": "Munich 2412", **munich}, {"name": "Munich J 386", **munich},
                      {"name": "Boston 10.185", "shape": "Bell krater", **boston},
                      {"name": "Boston 13.199", "shape": "Lekythos", **boston})
    assert_in_review(a)
    assert_in_review(b)
    assert "aa_2 (Munich J 386)" in a["note"] and "aa_1 (Munich 2412)" in b["note"]
    assert {c["match_status"], d["match_status"]} == {"no candidate"}


def test_buildings_and_sites():
    building, site = rows({"name": "Temple", "type": "Building"}, {"name": "Aegina", "type": "Site"})
    assert building["target"] == "https://aa.perseus.org/id/building/2026.01.0001"
    assert site["target"] == "https://aa.perseus.org/id/place/2026.01.0002"
    assert building["object_status"] == site["object_status"] == "permanent"


def test_a_decision_overrides_the_rule():
    [row] = rows({"name": "New York 11.185", "collection": MET}, decisions=decision())
    assert (row["target"], row["match_status"], row["object_number"]) == ("met:1", "decided", "11.185a–c, f, g")
    assert "A Person, 2026-12-23" in row["note"]


def test_a_decision_can_undo_an_automatic_match():
    [row] = rows({"name": "Harvard 1925.30.129", "collection": HARVARD}, decisions=decision(
        name="Harvard 1925.30.129", id_case="paap-id", target="", object_status="provisional"))
    assert row["target"] == "https://aa.perseus.org/id/object/2026.01.0001"


def test_a_false_match_can_be_sent_to_review_with_its_candidate():
    [row] = rows({"name": "Harvard 1925.30.129", "collection": HARVARD}, decisions=decision(
        name="Harvard 1925.30.129", id_case="review", target="", reason="Another object in the picture"))
    assert_in_review(row)
    assert row["candidates"] == "1925.30.129 ham:2"
    assert row["note"].startswith("Another object in the picture")


@pytest.mark.parametrize("wrong", [
    {"name": "New York 11.186"}, {"decided_by": ""}, {"target": "met:404"}, {"target": ""},
    {"id_case": "museum-id"}, {"id_case": "paap-id"}, {"id_case": "review"}, {"old_id": "aa_9999"},
])
def test_a_wrong_decision_stops_the_build(wrong):
    with pytest.raises(ValueError):
        rows({"name": "New York 11.185", "collection": MET}, decisions=decision(**wrong))


def test_two_builds_give_the_same_file_and_leave_the_decisions_alone(tmp_path):
    decisions = tmp_path / "decisions.csv"
    [row] = decision().values()
    decisions.write_text(",".join(DECISION_COLUMNS) + "\n" + ",".join(row[c] for c in DECISION_COLUMNS) + "\n")
    before, built = decisions.read_bytes(), []
    for n in (1, 2):
        out = tmp_path / f"{n}.csv"
        write_table(rows({"name": "New York 11.185", "collection": MET},
                         decisions=by_old_id(read_csv(decisions, DECISION_COLUMNS))), out)
        built.append(out.read_bytes())
    assert built[0] == built[1] and b"decided" in built[0]
    assert decisions.read_bytes() == before


def test_a_decision_survives_a_change_of_series():
    [row] = rows({"name": "New York 11.185", "collection": MET}, decisions=decision(
        id_case="paap-id", target="", object_status="permanent"), series="2027.02")
    assert (row["target"], row["object_status"], row["match_status"]) == (
        "https://aa.perseus.org/id/object/2027.02.0001", "permanent", "decided")


def test_two_records_with_one_target_both_say_so():
    a, b = rows({"name": "Harvard 1925.30.39", "collection": HARVARD},
                {"name": "Harvard 1925.30.39A-B", "collection": HARVARD})
    assert a["target"] == b["target"] == "ham:1"
    assert "Same target as aa_2" in a["note"] and "Same target as aa_1" in b["note"]


KANSAS = ({"name": "Nelson Atkins Mus. 31.80"}, {"name": "Kansas City 31.80"}, {"name": "Harvard 1925.30.129",
          "collection": HARVARD})


def shared(*targets: tuple[str, str, str]) -> dict[str, dict[str, str]]:
    """paap-id decisions, as (old_id, target, object_status)."""
    names = {f"aa_{n}": r["name"] for n, r in enumerate(KANSAS, start=1)}
    return {o: decision(old_id=o, name=names[o], id_case="paap-id", target=t, object_status=s)[o]
            for o, t, s in targets}


@pytest.mark.parametrize("series", ["2026.01", "2027.02"])
def test_two_records_can_share_one_paap_object(series):
    a, b, _ = rows(*KANSAS, series=series, decisions=shared(("aa_1", "aa_2", "provisional"),
                                                            ("aa_2", "", "provisional")))
    assert a["target"] == b["target"] == f"https://aa.perseus.org/id/object/{series}.0002"
    assert (a["id_case"], a["match_status"]) == ("paap-id", "decided")
    assert "Same target as aa_2" in a["note"] and "Same target as aa_1" in b["note"]


@pytest.mark.parametrize("wrong", [
    [("aa_1", "aa_1", "provisional")],                                        # itself
    [("aa_1", "aa_9999", "provisional")],                                     # no such record
    [("aa_1", "https://aa.perseus.org/id/object/2026.01.0002", "provisional")],  # an address, not a record
    [("aa_1", "aa_3", "provisional")],                                        # its target is a museum's object
    [("aa_1", "aa_2", "provisional"), ("aa_2", "aa_1", "provisional")],       # each names the other
    [("aa_1", "aa_2", "permanent")],                                          # one object, two statuses
])
def test_a_shared_object_must_be_the_other_records_own(wrong):
    with pytest.raises(ValueError):
        rows(*KANSAS, decisions=shared(*wrong))


# --- the committed table --------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def table() -> list[dict[str, str]]:
    return read_csv(TABLE / "perseus_matches.csv", COLUMNS)


def test_table_has_one_target_for_every_record(table):
    assert len(table) == 5859 == len(by_old_id(table)) == len({r["id"] for r in table})
    assert all(r["target"].startswith("https://") for r in table)


def test_table_shares_no_target_silently(table):
    by_target = defaultdict(list)
    for r in table:
        by_target[r["target"]].append(r)
    for sharing in by_target.values():
        for r in sharing:
            assert all(o["old_id"] in r["note"] for o in sharing if o is not r)


def test_table_shares_exactly_these_targets(table):
    by_target = defaultdict(set)
    for r in table:
        by_target[r["target"]].add(r["old_id"])
    assert sorted(sorted(ids) for ids in by_target.values() if len(ids) > 1) == [
        ["aa_2297", "aa_2309"],  # Met 24.97.14, one torso
        ["aa_4074", "aa_5824"],  # Kansas City 31.80
        ["aa_4294", "aa_5754"],  # Munich 2412 = J 386
    ]


def test_every_paap_target_is_the_object_of_one_of_its_records(table):
    own = {r["target"] for r in table if r["target"].endswith("/" + r["id"].removeprefix("Perseus:artifact:"))}
    assert {r["target"] for r in table if r["id_case"] == "paap-id"} <= own


def test_table_columns_agree_with_each_other(table):
    decisions = by_old_id(read_csv(TABLE / "perseus_decisions.csv", DECISION_COLUMNS))
    for r in table:
        ours = r["target"].startswith("https://aa.perseus.org/id/")
        assert ours == (r["id_case"] == "paap-id") == (r["object_status"] in ("provisional", "permanent")), r
        assert (r["match_status"] == "decided") == (r["old_id"] in decisions
                                                    and decisions[r["old_id"]]["id_case"] != "review"), r
        if r["match_status"] == "review":
            assert ours and r["note"], r
