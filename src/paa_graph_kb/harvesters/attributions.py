"""
Who made an object, as far as the museum's wording says so (forum: track-a/uncertain-assertions).

What each wording means ("Manner of", "School of", "?") is in attribution_rules.csv of paa_vocabularies, not here.
The rules are provisional: changing one needs a changed row and a rebuild. By its rule, a record becomes

    maker      made by the artist, or by the group that is named
    influence  the production was influenced by the artist
    group      made by a group ("School of Makron"), whose formation the artist influenced
    doubt      a doubtful statement about one of these (template 33), and no plain link
    text       nothing but the museum's words, which are kept in every case

A wording that has no row is kept as text, marked "unlisted", and listed by ``report_unlisted``.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Optional

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF

from paa_graph_kb.vocabularies.aat_tables import AAT, AttributionRule, attribution_rules
from paa_graph_kb.vocabularies.wordings import CRM, part_node, stage_doubt

STG = Namespace("https://aa.perseus.org/staging#")
ID = "https://aa.perseus.org/id/"
_GROUP = re.compile(r"\b(group|class|workshop)\b", re.I)
_GROUP_OF = re.compile(r"(group|class|workshop) of\b", re.I)


@dataclass
class Record:
    """One maker in a museum's record."""

    name: str
    before: str = ""  # the wording before the name: "Attributed to the"
    after: str = ""  # and after it: "? [DvB]"
    text: str = ""  # all of it, as the museum prints it
    role: Optional[str] = None


@dataclass
class Maker:
    """Where the artist's own data goes: a staging node, and the address in the graph."""

    node: URIRef
    iri: URIRef


def is_group(name: str) -> bool:
    """"Leagros Group", "Group of the Phineus Painter": a group. "Painter N, Thiasos Group": a painter."""
    return bool(_GROUP_OF.match(name) or _GROUP.search(name) and "painter" not in name.lower())


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _key(wording: str) -> str:
    """The wording as the table has it."""
    return re.sub(r"\s+the$", "", re.sub(r"\s+", " ", wording).strip().lower())


def split_name(name: str) -> tuple[str, str]:
    """(wording, name) where a museum has only the two together: "or Wedding Painter". The longest wording wins."""
    words = name.split()
    for n in range(len(words) - 1, 0, -1):
        before = " ".join(words[:n])
        if before.lower() != "the" and ("before", _key(before)) in attribution_rules():
            return before, " ".join(words[n:])
    return "", name


def _doubts(record: Record, rule: AttributionRule) -> set[str]:
    """Every doubt in the record: in the wording before the name, after it (first or last word), or in the name."""
    words = re.findall(r"\?|[^\W\d_]+", record.after.lower())
    after = [attribution_rules().get(("after", w)) for w in (words[:1] + words[-1:])]
    return ({rule.doubt} | {r.doubt for r in after if r} | ({"possibly"} if "?" in record.name else set())) - {""}


def stage_attributions(g: Graph, s: URIRef, records: list[Record],
                       maker_of: Callable[[int, str, bool], Maker]) -> None:
    """Stage an object's makers. ``maker_of(index, name, is_group)`` gives the node and address of one of them;
    it is called only for makers that the graph will name."""
    if not records:
        return
    rules = attribution_rules()
    unlisted = AttributionRule("", "before", "unlisted", "", "", "")
    before = [rules.get(("before", _key(r.before) or "(none)")) or unlisted for r in records]
    found = [rules.get(("name", _key(r.name))) or b for r, b in zip(records, before)]  # "Brygan" names no one
    doubts = [_doubts(r, b) for r, b in zip(records, before)]
    either = set()  # "X or Y": both are in doubt
    for i, b in enumerate(before):
        if "or" in doubts[i]:
            either |= {i, i - 1 if b.doubt == "or" else i + 1}
    whole = "; ".join(r.text for r in records)
    whole = re.sub(r"\bor; |; (?=or\b)", lambda m: m[0].replace(";", ""), whole)
    g.add((s, STG.attribution, Literal(whole, lang="en") if whole.isascii() else Literal(whole)))

    plain: set[URIRef] = set()
    doubtful: list[tuple[URIRef, URIRef, str, str]] = []
    for i, (record, rule) in enumerate(zip(records, found)):
        node = part_node(s, "attribution", i)
        g.add((s, STG.hasAttribution, node))
        in_doubt = bool(doubts[i]) or i in either
        g.add((node, STG.attributionRule, Literal("doubt" if in_doubt and rule.rule not in ("text", "unlisted")
                                                  else rule.rule)))
        if rule.rule == "unlisted":
            g.add((node, STG.unlistedWording, Literal(record.before)))
        if rule.rule in ("text", "unlisted"):
            continue
        name = record.name.replace("?", "").strip()
        if rule.rule != "group" and rule.named:
            name = f"{rule.named} {name}"
        group = rule.rule == "member" or is_group(name)
        # "Later | Mannerists" is not the group that the museum's record describes, but a part of it
        maker = named_group(s, name) if rule.rule == "member" and rule.named else maker_of(i, name, group)
        g.add((node, STG.maker, maker.node))
        g.add((maker.node, RDF.type, STG.Group if group else STG.Person))
        g.add((maker.node, STG.personIRI, maker.iri))
        g.add((maker.node, STG.personName, Literal(name)))
        if record.role:
            g.add((node, STG.personRole, Literal(record.role)))
        prop, value = CRM.P14_carried_out_by, maker.iri
        if rule.aat_id:
            g.add((node, STG.qualifierAAT, URIRef(AAT + rule.aat_id)))
        if rule.rule == "influence":
            prop = CRM.P15_was_influenced_by
        elif rule.rule == "group":
            the = "the " if record.before.lower().endswith(" the") else ""
            value = URIRef(f"{ID}group/{sha(f'group|{rule.aat_id}|{maker.iri}')}")
            g.add((node, STG.groupIRI, value))
            g.add((node, STG.groupName, Literal(f"{rule.named} {the}{name}")))
        if in_doubt:
            how = "probably" if "probably" in doubts[i] else "possibly"
            doubtful.append((prop, value, how, whole if i in either else record.text))
        else:
            plain.add(value)
            if rule.rule == "member":
                g.set((node, STG.attributionRule, Literal("maker")))
    for prop, value, how, words in doubtful:
        if value not in plain:
            stage_doubt(g, s, "production", prop, value, how, words)


def named_group(s: URIRef, name: str) -> Maker:
    source = s.rsplit("/", 1)[1].split(":")[0]  # equal names at two museums are not taken for one group
    key = sha(f"{source}|group|{name.lower()}")
    return Maker(URIRef(f"https://aa.perseus.org/staging/group/{int(key[:12], 16)}"), URIRef(f"{ID}group/{key}"))


def one_name_each(g: Graph) -> None:
    """Keep each maker's commonest name: the Met has "Euthymides" and "Euthymides, Potter" under one ULAN number."""
    used = Counter(g.objects(None, STG.maker))
    names: dict[URIRef, Counter[Literal]] = {}
    for node, name in g.subject_objects(STG.personName):
        if (iri := g.value(node, STG.personIRI)) is not None:
            names.setdefault(iri, Counter())[name] += used[node]  # type: ignore[index, arg-type]
    for node, iri in list(g.subject_objects(STG.personIRI)):
        best = min(names[iri].items(), key=lambda n: (-n[1], len(n[0]), n[0]))[0]  # type: ignore[index]
        g.set((node, STG.personName, best))


def report_unlisted(g: Graph) -> None:
    found = Counter(str(w) for w in g.objects(None, STG.unlistedWording))
    if found:
        print("⚠️  Wordings about a maker that attribution_rules.csv does not have; kept as text only:")
        for wording, n in found.most_common():
            print(f"    {n:5}  {wording}")
