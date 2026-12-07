"""The AAT tables (track-a/aat-audit): shape and lookups. The Getty check is paa_vocabularies/tools/aat_check.py."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from paa_graph_kb.vocabularies import aat_tables
from paa_graph_kb.vocabularies.aat_tables import AAT, COLUMNS, MATCHES, STATUSES, TABLES, VOC, as_graph, get_aat_uri, load_table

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


def test_lookup_matches_whole_words_only(tmp_path: Path) -> None:
    root = write(
        tmp_path, "classifications",
        "measuring devices,all,300207870,measuring devices (instruments),exact,proposed,,,",
        "limestone,all,300011286,limestone,exact,proposed,,,",
        "textiles,all,300014063,textiles (visual works),exact,proposed,,,",
        "fragments,all,300117130,fragments (object portions),exact,proposed,,,",
    )
    for term in ("Ring", "Stone", "Tile", "As", "Element"):  # each is inside a key, none is a key
        assert get_aat_uri(term, "classifications", root=root) is None
    assert get_aat_uri("Bowl fragment", "classifications", root=root) == AAT + "300117130"  # key in term, plural ignored
    assert get_aat_uri("Textile", "classifications", root=root) == AAT + "300014063"
    assert get_aat_uri("Measuring devices, brass", "classifications", root=root) == AAT + "300207870"


def test_lookup_prefers_the_longest_key(tmp_path: Path) -> None:
    root = write(
        tmp_path, "object_types",
        "statue,all,300047600,statues,exact,proposed,,,",
        "statuette,all,300189808,statuettes,exact,proposed,,,",
        "red-figure kylix,all,300000001,x,exact,proposed,,,",
        "kylix,all,300198842,kylikes,exact,proposed,,,",
        "cup,all,300043202,cups,exact,proposed,,,",
    )
    assert get_aat_uri("Statuette of a woman", "object_types", root=root) == AAT + "300189808"
    assert get_aat_uri("Red-figure kylix fragment", "object_types", root=root) == AAT + "300000001"
    assert get_aat_uri("Kylix, eye-cup", "object_types", root=root) == AAT + "300198842"  # longer key beats cup


def test_graph_has_one_node_per_linking_row(tmp_path: Path) -> None:
    root = write(tmp_path, "techniques", "red-figure,all,300020201,Red-figure,exact,proposed,,,",
                 "stamped,all,,,,proposed,,,")
    g = as_graph(root)
    assert sorted(str(o) for _, _, o in g.triples((None, VOC["term"], None))) == ["red-figure"]
    assert [str(o) for _, _, o in g.triples((None, VOC.aat, None))] == [AAT + "300020201"]


def test_tables_must_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PAA_AAT_TABLES")
    with pytest.raises(RuntimeError, match="PAA_AAT_TABLES"):
        aat_tables.tables_dir()


def test_unconfigured_error_names_a_sibling_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "paa_vocabularies" / "aat").mkdir(parents=True)
    (tmp_path / "paa_graph_kb").mkdir()
    monkeypatch.delenv("PAA_AAT_TABLES")
    monkeypatch.chdir(tmp_path / "paa_graph_kb")
    with pytest.raises(RuntimeError, match="export PAA_AAT_TABLES=.*paa_vocabularies/aat"):
        aat_tables.tables_dir()


def test_provenance_names_the_checkout_commit(tmp_path: Path) -> None:
    import subprocess

    root = write(tmp_path, "cultures", "a,all,300000001,one,exact,proposed,,,")
    assert aat_tables.tables_provenance(root).endswith("paa_vocabularies commit unknown")  # not a checkout
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    assert aat_tables.tables_provenance(root).endswith(f"paa_vocabularies commit {commit}")
    (tmp_path / "cultures.csv").write_text(HEADER, encoding="utf-8")
    assert aat_tables.tables_provenance(root).endswith("+dirty")
