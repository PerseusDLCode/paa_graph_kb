"""
Fetch the current Getty preferred label of AAT IDs.

    python -m paa_graph_kb.utils.aat_check [--out labels.tsv] [ID ...]

With no IDs, every ID that utils/aat_inventory.py finds. Writes one row per
ID: id, status, label (gvp:prefLabelGVP, English; en-US and en-GB count),
parent (gvp:parentString), type. Status is ``ok`` (an English preferred
label), ``no-english-label`` (the endpoint holds triples about the ID but no
English preferred label) or ``absent`` (no triples with the ID as subject:
never assigned, or retired).

The query is a POST to https://vocab.getty.edu/sparql.json: long GET queries
are refused (HTTP 403). Written to be reusable by the CI check on the
vocabulary tables (track-a/aat-audit, step 4).
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import requests  # type: ignore[import-untyped]

ENDPOINT = "https://vocab.getty.edu/sparql.json"
AAT = "http://vocab.getty.edu/aat/"
BATCH = 50
TIMEOUT = 120

QUERY = """\
PREFIX gvp: <http://vocab.getty.edu/ontology#>
PREFIX xl: <http://www.w3.org/2008/05/skos-xl#>
SELECT ?s ?label ?parent ?type WHERE {{
  VALUES ?s {{ {values} }}
  ?s gvp:prefLabelGVP/xl:literalForm ?label .
  FILTER(langMatches(lang(?label), "en"))
  OPTIONAL {{ ?s gvp:parentString ?parent }}
  OPTIONAL {{ ?s a ?type . FILTER(?type IN (gvp:Concept, gvp:Hierarchy, gvp:Guide)) }}
}}
"""


PRESENT = """\
SELECT ?s WHERE {{
  VALUES ?s {{ {values} }}
  FILTER EXISTS {{ ?s ?p ?o }}
}}
"""


@dataclass(frozen=True)
class Label:
    aat_id: str
    exists: bool  # an English preferred label
    label: str = ""
    parent: str = ""
    type: str = ""
    present: bool = True  # the endpoint holds triples about the ID

    @property
    def status(self) -> str:
        return "ok" if self.exists else "no-english-label" if self.present else "absent"


def _post(session: requests.Session, query: str) -> list[dict[str, dict[str, str]]]:
    r = session.post(ENDPOINT, data={"query": query}, headers={"Accept": "application/sparql-results+json"},
                     timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()["results"]["bindings"]  # type: ignore[no-any-return]


def fetch_labels(ids: Iterable[str], session: requests.Session | None = None) -> dict[str, Label]:
    """Current Getty label for each ID (a Label with exists=False when there is none)."""
    session = session or requests.Session()
    wanted = sorted(set(ids))
    found: dict[str, Label] = {}
    for start in range(0, len(wanted), BATCH):
        batch = wanted[start:start + BATCH]
        query = QUERY.format(values=" ".join(f"<{AAT}{i}>" for i in batch))
        for row in _post(session, query):
            aat_id = row["s"]["value"].removeprefix(AAT)
            old = found.get(aat_id)
            label = row["label"]["value"]
            if old is None or (old.type == "" and "type" in row):
                found[aat_id] = Label(
                    aat_id, True, label,
                    row.get("parent", {}).get("value", ""),
                    row.get("type", {}).get("value", "").rsplit("#", 1)[-1],
                )
    unlabelled = [i for i in wanted if i not in found]
    present: set[str] = set()
    for start in range(0, len(unlabelled), BATCH):
        values = " ".join(f"<{AAT}{i}>" for i in unlabelled[start:start + BATCH])
        present |= {row["s"]["value"].removeprefix(AAT) for row in _post(session, PRESENT.format(values=values))}
    return {i: found.get(i) or Label(i, False, present=i in present) for i in wanted}


def main() -> int:
    from paa_graph_kb.utils.aat_inventory import inventory

    parser = argparse.ArgumentParser(description="Fetch Getty AAT preferred labels")
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, help="write TSV here (default: stdout)")
    args = parser.parse_args()
    ids = args.ids or [u.aat_id for u in inventory(args.root)]
    labels = fetch_labels(ids)
    out = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(["aat_id", "status", "label", "parent", "type"])
    for lab in labels.values():
        writer.writerow([lab.aat_id, lab.status, lab.label, lab.parent, lab.type])
    counts = {st: sum(1 for lab in labels.values() if lab.status == st) for st in ("ok", "no-english-label", "absent")}
    print(f"{len(labels)} IDs: " + ", ".join(f"{n} {st}" for st, n in counts.items()), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
