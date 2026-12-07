"""
Fetch the current Getty preferred label of AAT IDs.

    python -m paa_graph_kb.utils.aat_check [--out labels.tsv] [ID ...]

With no IDs, every ID that utils/aat_inventory.py finds. Writes one row per
ID: id, status, label (the preferred term), parent (the preferred term of the
first broader concept). Status is ``ok`` (a preferred term), ``no-english-label``
(the endpoint holds triples about the ID but no preferred term) or ``absent``
(no triples with the ID as subject: never assigned, or retired).

The query is a POST to https://vocab.getty.edu/sparql: long GET queries are
refused (HTTP 403). On 2026-12-07 Getty's endpoint changed its data model (the
gvp:/skos-xl labels and /sparql.json of 2026-12-06 are gone; concepts are now
CIDOC-CRM / Linked Art): the preferred term is the name node typed
aat:300404670 (preferred terms). The labels themselves did not change.

    python -m paa_graph_kb.utils.aat_check --tables [DIR]

checks every linking row of the AAT tables (vocabularies/aat_tables.py; DIR defaults to
the configured tables directory): the ID must exist and its current preferred term must
equal ``aat_label``. Exit status 1 and one line per problem otherwise; this is what CI
runs on a pull request to the tables (track-a/aat-audit, step 4).
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import requests

ENDPOINT = "https://vocab.getty.edu/sparql"
AAT = "http://vocab.getty.edu/aat/"
BATCH = 50
TIMEOUT = 120

QUERY = """\
PREFIX crm: <http://www.cidoc-crm.org/cidoc-crm/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>
SELECT ?s ?label ?parent WHERE {{
  VALUES ?s {{ {values} }}
  ?s crm:P1_is_identified_by ?n .
  ?n crm:P2_has_type <http://vocab.getty.edu/aat/300404670> ; crm:P190_has_symbolic_content ?label .
  OPTIONAL {{
    ?s skos:broader ?b . ?b crm:P1_is_identified_by ?bn .
    ?bn crm:P2_has_type <http://vocab.getty.edu/aat/300404670> ; crm:P190_has_symbolic_content ?parent .
  }}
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
            if aat_id not in found:
                found[aat_id] = Label(aat_id, True, row["label"]["value"], row.get("parent", {}).get("value", ""))
    unlabelled = [i for i in wanted if i not in found]
    present: set[str] = set()
    for start in range(0, len(unlabelled), BATCH):
        values = " ".join(f"<{AAT}{i}>" for i in unlabelled[start:start + BATCH])
        present |= {row["s"]["value"].removeprefix(AAT) for row in _post(session, PRESENT.format(values=values))}
    return {i: found.get(i) or Label(i, False, present=i in present) for i in wanted}


def check_tables(root: Path | None = None, session: requests.Session | None = None) -> list[str]:
    """One message per linking row whose ID is absent from Getty or whose label is not Getty's."""
    from paa_graph_kb.vocabularies.aat_tables import TABLES, load_table

    rows = [(name, r) for name in TABLES for r in load_table(name, root) if r.links]
    labels = fetch_labels((r.aat_id for _, r in rows), session)
    problems = []
    for name, r in rows:
        got = labels[r.aat_id]
        if not got.exists:
            problems.append(f"{name}/{r.source_term}: {r.aat_id} has no preferred term at Getty ({got.status})")
        elif got.label != r.aat_label:
            problems.append(f"{name}/{r.source_term}: {r.aat_id} is {got.label!r} at Getty, the table has {r.aat_label!r}")
    return problems


def main() -> int:
    from paa_graph_kb.utils.aat_inventory import inventory

    parser = argparse.ArgumentParser(description="Fetch Getty AAT preferred labels")
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path, help="write TSV here (default: stdout)")
    parser.add_argument("--tables", nargs="?", const="", metavar="DIR", help="check the AAT tables instead")
    args = parser.parse_args()
    if args.tables is not None:
        problems = check_tables(Path(args.tables) if args.tables else None)
        for line in problems:
            print(line, file=sys.stderr)
        print(f"{len(problems)} problem(s)", file=sys.stderr)
        return 1 if problems else 0
    ids = args.ids or [u.aat_id for u in inventory(args.root)]
    labels = fetch_labels(ids)
    out = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
    writer = csv.writer(out, delimiter="\t", lineterminator="\n")
    writer.writerow(["aat_id", "status", "label", "parent"])
    for lab in labels.values():
        writer.writerow([lab.aat_id, lab.status, lab.label, lab.parent])
    counts = {st: sum(1 for lab in labels.values() if lab.status == st) for st in ("ok", "no-english-label", "absent")}
    print(f"{len(labels)} IDs: " + ", ".join(f"{n} {st}" for st, n in counts.items()), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
