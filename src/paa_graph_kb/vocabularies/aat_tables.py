"""
The reviewed AAT mapping tables (track-a/aat-audit): one CSV per category in aat/.

Columns: source_term (normalized), scope (``all`` or a source), aat_id, aat_label (as
fetched from Getty), match (exact / broader / related), status (proposed / reviewed /
rejected), reviewer, date, note.

A row links only when it has an ``aat_id`` and is not ``rejected``: a row without an ID
records a term for which no concept has been found. Every ID is checked against Getty by
``utils/aat_check.py`` (``--tables``).

Everything reads the tables through this module, so the directory can later point at a
checkout of the paa_vocabularies repository: set PAA_AAT_TABLES, or pass ``root``.
"""

from __future__ import annotations

import csv
import hashlib
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from rdflib import Graph, Literal, Namespace, URIRef

AAT = "http://vocab.getty.edu/aat/"
VOC = Namespace("https://aa.perseus.org/vocab#")
CATEGORIES = ("object_types", "materials", "techniques", "cultures", "classifications")  # search order for "all"
TABLES = (*CATEGORIES, "roles")
COLUMNS = ("source_term", "scope", "aat_id", "aat_label", "match", "status", "reviewer", "date", "note")
STATUSES = ("proposed", "reviewed", "rejected")
MATCHES = ("exact", "broader", "related")


@dataclass(frozen=True)
class Row:
    source_term: str
    scope: str
    aat_id: str
    aat_label: str
    match: str
    status: str
    reviewer: str
    date: str
    note: str

    @property
    def links(self) -> bool:
        return bool(self.aat_id) and self.status != "rejected"


def tables_dir(root: Path | None = None) -> Path:
    return Path(root or os.getenv("PAA_AAT_TABLES") or Path(__file__).parent / "aat")


@lru_cache(maxsize=None)
def _read(path: Path) -> tuple[Row, ...]:
    with open(path, newline="", encoding="utf-8") as f:
        return tuple(Row(**{c: (r[c] or "").strip() for c in COLUMNS}) for r in csv.DictReader(f))


def load_table(name: str, root: Path | None = None) -> tuple[Row, ...]:
    return _read(tables_dir(root) / f"{name}.csv")


def get_aat_uri(term: str, category: str = "all", source: str | None = None, root: Path | None = None) -> str | None:
    """AAT URI for a term (case-insensitive): an exact match first, then a partial one."""
    if not term:
        return None
    wanted = term.lower().strip()
    names = CATEGORIES if category == "all" else (category,)
    rows = [
        r for n in names for r in load_table(n, root)
        if r.links and r.scope in ("all", source or r.scope)
    ]
    for r in rows:
        if r.source_term == wanted:
            return AAT + r.aat_id
    for r in rows:
        if wanted in r.source_term or r.source_term in wanted:
            return AAT + r.aat_id
    return None


def get_aat_id(term: str, category: str = "all", source: str | None = None, root: Path | None = None) -> str | None:
    uri = get_aat_uri(term, category, source, root)
    return uri.rsplit("/", 1)[-1] if uri else None


def tables_version(root: Path | None = None) -> str:
    """SHA-256 over the table files, to name the table version a graph was built from."""
    h = hashlib.sha256()
    for name in TABLES:
        h.update((tables_dir(root) / f"{name}.csv").read_bytes())
    return h.hexdigest()


def as_graph(root: Path | None = None) -> Graph:
    """The linking rows as RDF, for the SPARQL templates to join on (run_constructs --vocab)."""
    g = Graph()
    for name in TABLES:
        for r in load_table(name, root):
            if r.links:
                node = URIRef(f"https://aa.perseus.org/vocab/{name}/{r.scope}/{r.source_term}".replace(" ", "_"))
                g.add((node, VOC.table, Literal(name)))
                g.add((node, VOC["term"], Literal(r.source_term)))
                g.add((node, VOC.scope, Literal(r.scope)))
                g.add((node, VOC.aat, URIRef(AAT + r.aat_id)))
    return g
