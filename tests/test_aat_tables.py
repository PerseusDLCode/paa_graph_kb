"""The AAT tables (track-a/aat-audit): shape, lookups, and the Getty check."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from paa_graph_kb.utils.aat_check import AAT, check_tables
from paa_graph_kb.vocabularies import aat_tables
from paa_graph_kb.vocabularies.aat_tables import COLUMNS, MATCHES, STATUSES, TABLES, VOC, as_graph, get_aat_uri, load_table

HEADER = ",".join(COLUMNS) + "\n"


def write(root: Path, name: str, *rows: str) -> Path:
    for table in TABLES:
        (root / f"{table}.csv").write_text(HEADER, encoding="utf-8")
    (root / f"{name}.csv").write_text(HEADER + "".join(r + "\n" for r in rows), encoding="utf-8")
    aat_tables._read.cache_clear()
    return root


@pytest.mark.parametrize("name", TABLES)
def test_committed_tables_are_well_formed(name: str) -> None:
    rows = load_table(name)
    assert rows
    assert len({(r.source_term, r.scope) for r in rows}) == len(rows)
    for r in rows:
        assert r.source_term == r.source_term.lower().strip() and r.status in STATUSES
        if r.aat_id:
            assert re.fullmatch(r"3\d{8}", r.aat_id) and r.aat_label and r.match in MATCHES
        else:
            assert not r.aat_label and not r.match


def test_lookup_exact_then_partial_and_only_linking_rows(tmp_path: Path) -> None:
    root = write(
        tmp_path, "materials",
        "marble,all,300011443,marble (rock),exact,proposed,,,",
        "tin,all,,,,proposed,,,was 300000001",
        "gold,all,300011021,gold (metal),exact,rejected,,,",
        "bone,met,300011798,bone (material),exact,proposed,,,",
    )
    assert get_aat_uri("Marble", "materials", root=root) == AAT + "300011443"
    assert get_aat_uri("white marble", "materials", root=root) == AAT + "300011443"
    assert get_aat_uri("tin", "materials", root=root) is None  # no concept found
    assert get_aat_uri("gold", "materials", root=root) is None  # rejected
    assert get_aat_uri("bone", "materials", root=root) == AAT + "300011798"  # no source given: any scope
    assert get_aat_uri("bone", "materials", source="ham", root=root) is None  # another source's row


def test_graph_has_one_node_per_linking_row(tmp_path: Path) -> None:
    root = write(tmp_path, "techniques", "red-figure,all,300020201,Red-figure,exact,proposed,,,",
                 "stamped,all,,,,proposed,,,")
    g = as_graph(root)
    assert sorted(str(o) for _, _, o in g.triples((None, VOC["term"], None))) == ["red-figure"]
    assert [str(o) for _, _, o in g.triples((None, VOC.aat, None))] == [AAT + "300020201"]


class Getty:
    """300000001 has the label 'one'; 300000002 has another label than the table's; the rest are absent."""

    def post(self, url: str, data: dict[str, str], **kwargs: Any) -> Any:
        q = data["query"]
        rows = ([{"s": {"value": AAT + "300000001"}, "label": {"value": "one"}},
                 {"s": {"value": AAT + "300000002"}, "label": {"value": "two (current)"}}]
                if "300404670" in q else [])

        class Response:
            def raise_for_status(self) -> None: ...
            def json(self) -> Any:
                return {"results": {"bindings": rows}}

        return Response()


def test_check_tables_reports_absent_ids_and_changed_labels(tmp_path: Path) -> None:
    root = write(
        tmp_path, "cultures",
        "a,all,300000001,one,exact,proposed,,,",
        "b,all,300000002,two,exact,proposed,,,",
        "c,all,300000003,three,exact,proposed,,,",
        "d,all,,,,proposed,,,",
        "e,all,300000004,four,exact,rejected,,,",
    )
    problems = check_tables(root, Getty())  # type: ignore[arg-type]
    assert len(problems) == 2
    assert "b: 300000002 is 'two (current)'" in problems[0]
    assert "c: 300000003 has no preferred term" in problems[1]
