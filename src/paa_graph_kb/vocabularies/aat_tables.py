"""
The reviewed AAT mapping tables (track-a/aat-audit): one CSV per category in the aat/ directory of
the paa_vocabularies repository (track-a/aat-tables-to-vocabularies).

Columns: source_term (normalized), scope (``all`` or a source), aat_id, aat_label (as
fetched from Getty), match (exact / broader / related), status (proposed / reviewed /
rejected), reviewer, date, note.

A row links only when it has an ``aat_id`` and is not ``rejected``: a row without an ID
records a term for which no concept has been found. Every ID is checked against Getty by
``tools/aat_check.py`` of paa_vocabularies, which runs on every pull request there.

Everything reads the tables through this module. They are not part of this repository: set
PAA_AAT_TABLES to the ``aat`` directory of a paa_vocabularies checkout, or pass ``root`` (the
tests use the small fixture in tests/fixtures/aat).
"""

from __future__ import annotations

import csv
import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TextIO

from rdflib import Graph, Literal, Namespace, URIRef

AAT = "http://vocab.getty.edu/aat/"
VOC = Namespace("https://aa.perseus.org/vocab#")
CATEGORIES = ("object_types", "materials", "techniques", "cultures", "classifications")  # search order for "all"
TABLES = (*CATEGORIES, "roles")
RULES = "attribution_rules.csv"
COIN_ROLES, COIN_PEOPLE = "coin_roles.csv", "coin_people.csv"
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
    path = root or os.getenv("PAA_AAT_TABLES")
    if not path:
        message = ("AAT tables not configured: set PAA_AAT_TABLES to the aat/ directory of a "
                   "paa_vocabularies checkout, or pass --vocab")
        sibling = Path.cwd().parent / "paa_vocabularies" / "aat"
        if sibling.is_dir():
            message += f"\nA checkout is at {sibling}: export PAA_AAT_TABLES={sibling}"
        raise RuntimeError(message)
    return Path(path)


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


@dataclass(frozen=True)
class AttributionRule:
    """How the graph records one wording around a maker's name (attribution_rules.csv; paa_vocabularies README)."""

    wording: str  # lower-cased, without a last "the"
    position: str  # before or after the name, or the "name" itself
    rule: str  # maker, influence, group, member or text; empty for a wording after the name
    named: str  # words that belong before the name: "School of"
    doubt: str  # possibly, probably, or; empty when there is none
    aat_id: str


def _open(path: Path, what: str) -> TextIO:
    if not path.exists():
        raise RuntimeError(f"No {path.name} in {path.parent}: {what} are missing from this checkout of "
                           "paa_vocabularies. Update it to a version that has the table.")
    return open(path, newline="", encoding="utf-8")


def attribution_rules(root: Path | None = None) -> dict[tuple[str, str], AttributionRule]:
    """The rules by (position, wording). A rejected row is left out, so its wording is kept as text only."""
    return _read_rules(tables_dir(root) / RULES)


@lru_cache(maxsize=None)
def _read_rules(path: Path) -> dict[tuple[str, str], AttributionRule]:
    with _open(path, "the makers' rules") as f:
        return {(r["position"], r["wording"]): AttributionRule(**{k: r[k] for k in AttributionRule.__annotations__})
                for r in csv.DictReader(f) if r["status"] != "rejected"}


def coin_roles(root: Path | None = None) -> dict[str, str]:
    """What HAM's prefix makes a person to a coin: issuer, authority, portrait, or "" for no role. A rejected row
    gives none."""
    return _read_coins(tables_dir(root) / COIN_ROLES, "prefix", "role")


def coin_people(root: Path | None = None) -> dict[str, str]:
    """HAM's personids that are not one person: group, nobody or several. A rejected row gives ""."""
    return _read_coins(tables_dir(root) / COIN_PEOPLE, "personid", "kind")


@lru_cache(maxsize=None)
def _read_coins(path: Path, key: str, value: str) -> dict[str, str]:
    with _open(path, "the rules for people on coins") as f:
        return {r[key]: "" if r["status"] == "rejected" else r[value] for r in csv.DictReader(f)}


def tables_version(root: Path | None = None) -> str:
    """SHA-256 over the table files, to name the table version a graph was built from."""
    h = hashlib.sha256()
    for name in TABLES:
        h.update((tables_dir(root) / f"{name}.csv").read_bytes())
    for name in (RULES, COIN_ROLES, COIN_PEOPLE):
        if (path := tables_dir(root) / name).exists():
            h.update(path.read_bytes())
    return h.hexdigest()


def tables_provenance(root: Path | None = None) -> str:
    """The table hash and the checkout's commit ("+dirty" if edited; "unknown" if the tables are not in a git
    checkout or git is absent, so that a graph built from an untracked copy says so)."""
    version = f"sha256 {tables_version(root)}"
    directory = str(tables_dir(root))

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True)
        except OSError:  # git is not installed
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    commit = git("rev-parse", "HEAD")
    if not commit:
        return version + "; paa_vocabularies commit unknown"
    dirty = git("status", "--porcelain", "--", ".")
    return version + f"; paa_vocabularies commit {commit}" + ("+dirty" if dirty else "")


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
