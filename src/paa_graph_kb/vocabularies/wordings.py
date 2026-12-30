"""
What a museum's wording says for certain, and what it only thinks possible (forum: track-a/uncertain-assertions).

    "Greek, Attic?"       Greek is certain; the doubt is about a detail and stays in the text
    "Roman?"              possibly Roman
    "Greek or Etruscan"   possibly Greek, possibly Etruscan

Every museum's staging reads cultures, materials and object types through ``stage_concepts``: a certain concept
gets the plain AAT link, a doubtful one a stg:hasDoubt node, which template 33 writes as an attribute
assignment. The wording itself is staged by the caller, whatever is decided here.

The rule reads most wordings; doubtful_wordings.csv, beside this file, corrects those that it gets wrong.
"""

from __future__ import annotations

import csv
import html
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, NamedTuple, Optional

from rdflib import Graph, Literal, Namespace, URIRef

from paa_graph_kb.vocabularies.aat_tables import AAT, get_aat_uri, load_table

STG = Namespace("https://aa.perseus.org/staging#")
CRM = Namespace("http://www.cidoc-crm.org/cidoc-crm/")
DEGREES = {"possibly": URIRef(AAT + "300435722"), "probably": URIRef(AAT + "300435721")}

_MARK = re.compile(r"\?|\bpossibl[ey]\b|\bprobabl[ey]\b|\bperhaps\b|\blikely\b|\bapparently\b|\bpresumably\b"
                   r"|\bseemingly\b", re.I)
_PROBABLY = re.compile(r"probabl|likely|presumabl|seemingly|apparently", re.I)
_OR = re.compile(r"\bor\b", re.I)
_UNKNOWN = re.compile(r"\buncertain\b", re.I)
_OPEN = re.compile(r"^(later|earlier|modern|environs)\b", re.I)  # "Hellenistic or later": no second term
# "Statue of Pan or Melanthios": the doubt is about the subject, the type is certain
_SUBJECT = re.compile(r"^(?P<type>[^,?]*?)\s*(?:,| of | in the form of | with | wearing | on )", re.I)

# Words in which the tables would find a shorter term that is wrong: "South Italian" (modern Italian), "Indo-Greek"
# (Greek), "Graeco-Persian" (Persian), electrum (silver). They link only through a row of their own.
_WHOLE_WORDS = re.compile(r"south italian|indo-greek|gra?eco-\w+|electrum", re.I)
_REPLICA = re.compile(r"electrotype", re.I)  # "Electrotype of gold original" is not gold
# AAT's Italian (culture or style) is the modern one. An object with no date range may be ancient.
_MODERN = {AAT + "300111198"}
_MODERN_FROM = 1000


class Reading(NamedTuple):
    certain: tuple[str, ...]
    doubtful: tuple[str, ...]
    degree: str  # of the doubtful terms: "possibly" or "probably"


class Field(NamedTuple):
    """One field of a museum's record."""

    name: str  # "culture", "material", "object type", "technique"
    value: Optional[str]
    category: str  # the AAT table
    link: URIRef  # staging property for a certain concept


# How the graph links an object to each field's concept
PROPERTIES = {"culture": CRM.P2_has_type, "object type": CRM.P2_has_type, "material": CRM.P45_consists_of}


@lru_cache(maxsize=None)
def corrections() -> dict[str, Reading]:
    with open(Path(__file__).with_name("doubtful_wordings.csv"), newline="", encoding="utf-8") as f:
        return {r["wording"]: Reading(_terms(r["certain"]), _terms(r["doubtful"]), degree(r["wording"]))
                for r in csv.DictReader(f)}


def _terms(cell: str) -> tuple[str, ...]:
    return tuple(t for t in cell.split(" | ") if t)


def plain(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", value))).strip()


def in_doubt(value: str) -> bool:
    return bool(_MARK.search(value) or _OR.search(value))


def degree(value: str) -> str:
    """ "probably" is stronger than "possibly"; "?", "perhaps" and a bare "or" are "possibly"."""
    return "probably" if _PROBABLY.search(value) else "possibly"


def _clean(text: str) -> str:
    text = re.sub(r"\(\s*\)", "", _MARK.sub("", text))
    return re.sub(r"\s+", " ", text).strip(" ,;()[]")


def _segments(value: str) -> list[str]:
    """Split at commas and semicolons outside brackets."""
    out, depth = [""], 0
    for c in value:
        depth += (c in "([") - (c in ")]")
        if c in ",;" and depth <= 0:
            out.append("")
        else:
            out[-1] += c
    return [s.strip() for s in out if s.strip()]


def read(value: str, field: str) -> Reading:
    """The certain and the doubtful terms of a wording."""
    value = plain(value)
    if field in ("culture", "material") and value in corrections():
        return corrections()[value]
    if not in_doubt(value):
        return Reading(() if _UNKNOWN.search(value) else (value,), (), "")
    how = degree(value)
    parts = _segments(value)
    head = parts[0]
    if field == "object type":
        first = min(m.start() for m in (_MARK.search(value), _OR.search(value)) if m)
        listed = re.search(r",\s*or\b", value)
        subject = _SUBJECT.match(value)
        if subject and len(subject["type"]) < first and not listed:
            return Reading((subject["type"],), (), "")
        if len(parts) > 1 and listed:
            return Reading((), tuple(_clean(_OR.sub("", p)) for p in parts), how)
    # "(?)" doubts the word before it; "(perhaps Black Sea area)" is a detail of its own
    bare = re.sub(r"\(([^)]*)\)", lambda m: "" if re.sub(r"[\s?]", "", m[1]) else m[0], head)
    if not in_doubt(bare):
        return Reading((_clean(bare),), (), "")
    certain: tuple[str, ...] = ()
    texts = _OR.split(bare)
    if field == "object type" and re.search(r"\bfragments?\b", bare, re.I):  # "Kylix fragment?" is a fragment
        certain = ("fragment",)
        texts = [re.sub(r"\bfragments?\b", "", t, flags=re.I) for t in texts]
    return Reading(certain, tuple(t for t in map(_clean, texts) if t and not _OPEN.match(t)), how)


def concept(term: str, category: str, latest: Optional[int] = None) -> Optional[str]:
    """The AAT concept for a certain or doubtful term. ``latest``: the last year the object may date from."""
    if _REPLICA.search(term):
        return None
    if category == "cultures":  # "Greek, South Italian, Apulian", "Italy, Etruscan": the first part that has one
        found = next((uri for part in _segments(term) if (uri := _lookup(part, category))), None)
    else:
        found = _lookup(term, category)
    return None if found in _MODERN and (latest is None or latest < _MODERN_FROM) else found


def _lookup(term: str, category: str) -> Optional[str]:
    for word in _WHOLE_WORDS.findall(term):
        for row in load_table(category):
            if row.links and row.source_term == word.lower():
                return AAT + row.aat_id
    return get_aat_uri(_WHOLE_WORDS.sub(" ", term), category=category)


def stage_concepts(g: Graph, s: URIRef, fields: Iterable[Field], latest: Optional[int] = None) -> None:
    """Link the object to every certain concept, and record the doubtful ones."""
    linked: set[tuple[URIRef, str]] = set()
    doubts: list[tuple[URIRef, str, str, str]] = []
    for field in fields:
        if not field.value:
            continue
        reading = read(field.value, field.name)
        prop = PROPERTIES.get(field.name, field.link)
        for term in reading.certain:
            if uri := concept(term, field.category, latest):
                g.add((s, field.link, URIRef(uri)))
                linked.add((prop, uri))
        for term in reading.doubtful:
            if uri := concept(term, field.category, latest):
                doubts.append((prop, uri, reading.degree, f"{field.name.capitalize()}: {plain(field.value)}"))
    for prop, uri, how, words in doubts:
        if (prop, uri) not in linked:  # another field is certain of it
            stage_doubt(g, s, "object", prop, URIRef(uri), how, words)


def part_node(s: URIRef, kind: str, n: int) -> URIRef:
    """A staging node for the n-th part of an object. It ends in digits: a name that starts with a letter would
    make rdflib declare a namespace for every object, which is very slow to write."""
    base, key = str(s).split("/o/")
    return URIRef(f"{base}/{kind}/{key}/{n}")


def stage_doubt(g: Graph, s: URIRef, about: str, prop: URIRef, value: URIRef, how: str, words: str) -> None:
    """One doubtful statement about the "object" or its "production"."""
    node = part_node(s, "doubt", len(list(g.objects(s, STG.hasDoubt))))
    g.add((s, STG.hasDoubt, node))
    g.add((node, STG.doubtAbout, Literal(about)))
    g.add((node, STG.doubtProperty, prop))
    g.add((node, STG.doubtValue, value))
    g.add((node, STG.doubtDegree, DEGREES[how]))
    g.add((node, STG.doubtWording, Literal(words, lang="en")))
