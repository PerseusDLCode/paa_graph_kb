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
import re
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


def _tokens(text: str) -> tuple[str, ...]:
    """Lower-cased words, each without its plural ending, so that "Coin" and "coins" compare equal."""
    words = re.findall(r"[^\W_]+", text.lower())
    return tuple(w[:-3] + "y" if w.endswith("ies") and len(w) > 4
                 else w[:-1] if w.endswith("s") and not w.endswith(("ss", "us", "is")) and len(w) > 3
                 else w for w in words)


def _contains(words: tuple[str, ...], key: tuple[str, ...]) -> bool:
    return bool(key) and any(words[i:i + len(key)] == key for i in range(len(words) - len(key) + 1))


def get_aat_uri(term: str, category: str = "all", source: str | None = None, root: Path | None = None) -> str | None:
    """AAT URI for a term (case-insensitive).

    The row whose term occurs in the given term as whole words (plural endings ignored) and is
    longest wins, so "Bowl fragments" gets "fragments" and "red-figure kylix" gets "red-figure"; a
    term never matches a longer key that merely contains it ("ring" is not "measuring devices").
    On a tie the earlier category and row win.
    """
    if not term:
        return None
    words = _tokens(term)
    names = CATEGORIES if category == "all" else (category,)
    best: tuple[int, int, int, str] | None = None
    for n, name in enumerate(names):
        for i, r in enumerate(load_table(name, root)):
            if r.links and r.scope in ("all", source or r.scope) and _contains(words, key := _tokens(r.source_term)):
                rank = (-len(key), -len(r.source_term), n * 100000 + i, r.aat_id)
                best = min(best, rank) if best else rank
    return AAT + best[3] if best else None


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
