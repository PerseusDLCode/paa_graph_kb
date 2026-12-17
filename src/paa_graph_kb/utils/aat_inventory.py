"""
List every AAT ID the project emits or looks up, and where it is used.

    python -m paa_graph_kb.utils.aat_inventory [--root .] [--out inventory.tsv]

Scans the Python source, the AAT tables (vocabularies/aat/*.csv, the aat_id
column only), the SPARQL templates and demo queries, the tests and the
hand-made mapping files in data/reconciliation/ for 9-digit AAT IDs. One
row per occurrence: id, kind, term (when the line pairs the ID with one),
file, line, and the line's own comment. ``kind`` says how the ID is used:
a row of an AAT table (``table:<name>``), a term table or role cascade in a
template, a hand-made mapping file, or ``other``.
Part of track-a/aat-audit (docs/forum.org, track-a/aat-vocabulary-tables).
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

ID = re.compile(r"(?<![0-9])(3[0-9]{8})(?![0-9])")
TEMPLATE_TERM = re.compile(r'\(\s*"([^"]+)"\s+aat:(3[0-9]{8})\s*\)')
ROLE_TERM = re.compile(r'CONTAINS\(\?\w+,\s*"([^"]+)"\)\s*,\s*aat:(3[0-9]{8})')
MANUAL_TERM = re.compile(r"^([^#:]+):\s*aat:(3[0-9]{8})")

SCAN = ("src", "tests", "queries", "data/reconciliation")
SUFFIXES = {".py", ".rq", ".txt", ".sh", ".toml", ".csv"}
SKIP_PARTS = {"contexts", "__pycache__"}


@dataclass(frozen=True)
class Use:
    aat_id: str
    kind: str
    term: str
    file: str
    line: int
    comment: str


def scan_file(path: Path, rel: str) -> Iterator[Use]:
    for n, text in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not ID.search(text):
            continue
        comment = text.split("#", 1)[1].strip() if "#" in text else ""
        term, kind = "", "other"
        if (m := TEMPLATE_TERM.search(text)):
            term, kind = m.group(1), f"template-table:{path.name}"
        elif (m := ROLE_TERM.search(text)):
            term, kind = m.group(1), f"template-role:{path.name}"
        elif path.parent.name == "reconciliation" and (m := MANUAL_TERM.match(text)):
            term, kind = m.group(1).strip(), f"manual:{path.name}"
        elif path.parent.name == "templates":
            kind = f"template:{path.name}"
        elif rel.startswith("tests/"):
            kind = "test"
        for aat_id in ID.findall(text):
            if m and aat_id != m.group(2):
                continue  # a second ID on a line that pairs one with a term
            yield Use(aat_id, kind, term, rel, n, comment)


def scan_table(path: Path, rel: str) -> Iterator[Use]:
    """The rows of an AAT table: the aat_id column, with the row's term and note."""
    with open(path, newline="", encoding="utf-8") as f:
        for n, row in enumerate(csv.DictReader(f), 2):
            if row["aat_id"]:
                yield Use(row["aat_id"], f"table:{path.stem}", row["source_term"], rel, n, row["note"])


def inventory(root: Path) -> list[Use]:
    uses: list[Use] = []
    for top in SCAN:
        base = root / top
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.suffix in SUFFIXES and path.is_file() and not SKIP_PARTS & set(path.parts):
                rel = str(path.relative_to(root))
                uses.extend(scan_table(path, rel) if path.suffix == ".csv" else scan_file(path, rel))
    return uses


def by_id(uses: list[Use]) -> dict[str, list[Use]]:
    grouped: dict[str, list[Use]] = defaultdict(list)
    for use in uses:
        grouped[use.aat_id].append(use)
    return dict(sorted(grouped.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description="Inventory of AAT IDs used in the repository")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, help="write TSV here (default: stdout)")
    args = parser.parse_args()
    uses = inventory(args.root)
    out = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(["aat_id", "kind", "term", "file", "line", "comment"])
    for u in uses:
        writer.writerow([u.aat_id, u.kind, u.term, u.file, u.line, u.comment])
    print(f"{len(uses)} uses of {len(by_id(uses))} distinct IDs", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
