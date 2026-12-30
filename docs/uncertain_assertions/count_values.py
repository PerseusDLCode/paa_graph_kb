"""Count the values a museum is not sure of, by kind (forum: track-a/uncertain-assertions).

    PAA_AAT_TABLES=../paa_vocabularies/aat python docs/uncertain_assertions/count_values.py

Reads the caches in data/, writes doubtful_values.csv and maker_qualifiers.csv beside this file, and prints
the totals. Analysis only: nothing imports it.

Kinds: statement ("Roman?"), choice ("Greek or Etruscan"), detail ("Greek, Attic?": Greek is certain),
unknown ("Uncertain Mint": the museum does not know, which is not a doubt about something it says).
Sorted by rule (kind_of); HAND corrects what the rule gets wrong, after reading every culture and material.
"""
import csv
import glob
import html
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from paa_graph_kb.vocabularies.aat_mappings import get_aat_uri

HERE = Path(__file__).parent
# The rule that HAM and Cleveland shared until the build of 2026-12-30 (now vocabularies/wordings.py)
_NO_LINK = re.compile(r"\?|\bor\b|\bpossibly\b|south italian|gra?eco-|indo-greek|electrum|electrotype", re.I)


def linkable(term: str) -> str:
    return "" if _NO_LINK.search(term) else term


WORDS = r"\bpossibl[ey]\b|\bprobabl[ey]\b|\bperhaps\b|\blikely\b|\bapparently\b|\bpresumably\b|\bseemingly\b"
MARK = re.compile(r"\?|" + WORDS, re.I)
OR = re.compile(r"\bor\b", re.I)
UNKNOWN = re.compile(r"\buncertain\b", re.I)
OPEN = re.compile(r"^(later|earlier|modern|environs)\b", re.I)

# (certain, doubtful) by hand. Doubtful empty: a detail. More than one doubtful: a choice.
D = "detail"
HAND: dict[str, tuple[list[str], list[str]]] = {
    # Met cultures: the second alternative is a culture of its own, not a kind of Greek
    "Greek, South Italian or Etruscan": ([], ["Greek", "Etruscan"]),
    "Greek, Attic or Etruscan": ([], ["Greek", "Etruscan"]),
    "Greek, South Italian or Roman": ([], ["Greek", "Roman"]),
    "Greek, Ptolemaic or Roman": ([], ["Greek", "Roman"]),
    "Greek, Ptolemaic or Roman, Egyptian": ([], ["Greek", "Roman"]),
    "Hellenistic, Roman, or Islamic": ([], ["Hellenistic", "Roman", "Islamic"]),
    # Cleveland puts the place first
    "South Italy, Locri (?), Greek": (["Greek"], []),
    "Italy, Etruscan, probably Praenestine": (["Etruscan"], []),
    "Italy, Roman, Alexandrian(?)": (["Roman"], []),
    "Greek, Hellenistic, or Roman": ([], ["Greek", "Roman"]),
    "Italy, Etruscan or modern forgery": ([], ["Etruscan"]),
    "Greek, Corinthian or modern forgery": ([], ["Greek"]),
    "Italy, Roman(?)": ([], ["Roman"]),
    "Italy, Roman (?)": ([], ["Roman"]),
    "Aegean, Minoan(?), Bronze Age": (["Aegean"], ["Minoan"]),
    "Italy(?), Roman": (["Roman"], []),
    "probably Syria, Roman": (["Roman"], []),
    "probably Turkey, Roman": (["Roman"], []),
    "Sicily(?), Greek, Severe period": (["Greek"], []),
    "Greece or Italy, Rome (?)": ([], ["Greece", "Rome"]),
    "Sardinia, probably Nuragic culture": ([], ["Nuragic"]),
    # HAM materials: only the source of the marble, or a second material, is in doubt
    "Marble from northwest (?) Asia Minor": (["Marble"], []),
    "Thasian (?) marble": (["Marble"], []),
    "Pentelic (?) marble": (["Marble"], []),
    "Marble from Greek islands (?)": (["Marble"], []),
    "Marble from mainland Greece (?)": (["Marble"], []),
    "Marble from Asia Minor (?)": (["Marble"], []),
    "Italian marble (?)": (["Marble"], []),
    "Marble seemingly from western Asia Minor": (["Marble"], []),
    "Marble from the Greek islands or Western Asia Minor": (["Marble"], []),
    "Low-grade marble from northwest Asia Minor or Propontis, with streaks of grey": (["Marble"], []),
    "Green glaze, gold neck and handle (neck possibly modern)": (["Gold"], []),
    "Silver coin set in gold-plated(?) spoon": (["Silver"], []),
    "Mosaic on plaster with iron?": (["Plaster"], ["Iron"]),
    "Stone (?) glued onto clear chalcedony": (["Chalcedony"], ["Stone"]),
    "Terracotta? Earthenware?": ([], ["Terracotta", "Earthenware"]),
    "Fibula: leaded bronze or leaded copper; Pin: Copper": (["Copper"], ["leaded bronze", "leaded copper"]),
    "Bead: Bronze; Pin: Copper or low-tin bronze": (["Bronze"], ["Copper", "low-tin bronze"]),
    "Copper alloy, glass or amber inlays": (["Copper alloy"], ["Glass", "Amber"]),
    "Layered stone, probably carnelian": (["Layered stone"], ["Carnelian"]),
    # Met materials
    "Silver ? Bronze ?": ([], ["Silver", "Bronze"]),
    "Silver ? Bronze": ([], ["Silver", "Bronze"]),
    "Marble-Italian ?": (["Marble"], []),
    "Marble-Parian ?": (["Marble"], []),
    "Jasper, Bronze??": (["Jasper"], ["Bronze"]),
    "Chalcedony, burnt carnelian ?": (["Chalcedony"], ["Carnelian"]),
    "Amber, bronze, bone or ivory": (["Amber", "Bronze"], ["Bone", "Ivory"]),
    "Amber, bronze, ivory or bone": (["Amber", "Bronze"], ["Ivory", "Bone"]),
    "Gold, Amethyst (or glass ?)": (["Gold"], ["Amethyst", "Glass"]),
    "Garnet, beryl ?": (["Garnet"], ["Beryl"]),
    "Gold, turquoise ?": (["Gold"], ["Turquoise"]),
    "Gold, garnet ?": (["Gold"], ["Garnet"]),
    "Gold, iron ??": (["Gold"], ["Iron"]),
    "Glass, rock crystal, gold (?)": (["Glass", "Rock crystal"], ["Gold"]),
    "Bronze, amber perhaps": (["Bronze"], ["Amber"]),
    "Bronze, ivory possibly hippopotamus": (["Bronze", "Ivory"], []),
    "Beryl, yellow, or Topaz": ([], ["Beryl", "Topaz"]),
}
# "Statue of Pan or Melanthios": the doubt is about the subject, the type is certain
SUBJECT = re.compile(r"^(?P<type>[^,?]*?)\s*(?:,| of | in the form of | with | wearing | on )", re.I)


def plain(value: object) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(value)))).strip()


def clean(text: str) -> str:
    text = re.sub(r"\(\s*\)", "", MARK.sub("", text))
    return re.sub(r"\s+", " ", text).strip(" ,;()[]")


def segments(value: str) -> list[str]:
    """Split at commas and semicolons outside brackets."""
    out, depth = [""], 0
    for c in value:
        depth += (c in "([") - (c in ")]")
        if c in ",;" and depth <= 0:
            out.append("")
        else:
            out[-1] += c
    return [s.strip() for s in out if s.strip()]


def kind_of(value: str, field: str) -> tuple[str, list[str], list[str], str]:
    """(kind, certain terms, doubtful terms, rule or hand)"""
    if value in HAND and field in ("culture", "material"):
        certain, doubtful = HAND[value]
        kind = D if not doubtful else "choice" if len(doubtful) > 1 or OR.search(value) else "statement"
        return kind, certain, doubtful, "hand"
    if field == "place":
        value = segments(value)[-1]  # HAM gives the whole path: "Ancient & Byzantine World, Europe, Attica?"
        if UNKNOWN.search(value):
            return "unknown", [], [], "rule"
    if UNKNOWN.search(value) and not MARK.search(value):
        return "unknown", [], [], "rule"
    if field == "date":  # a whole date is doubted, or two are offered; no part of it is a detail
        return ("choice" if OR.search(value) else "statement"), [], [value], "rule"
    parts = segments(value)
    head = parts[0]
    if field == "object type":
        first = min(m.start() for m in (MARK.search(value), OR.search(value)) if m)
        m = SUBJECT.match(value)
        if m and m.start("type") + len(m["type"]) < first and not re.search(r",\s*or\b", value):
            return D, [m["type"]], [], "rule"
        if len(parts) > 1 and re.search(r",\s*or\b", value):
            return "choice", [], [clean(OR.sub("", p)) for p in parts], "rule"
    # "(?)" doubts the word before it; "(perhaps Black Sea area)" is a detail of its own
    bare = re.sub(r"\(([^)]*)\)", lambda m: "" if re.sub(r"[\s?]", "", m[1]) else m[0], head)
    fragment = ["fragment"] if field == "object type" and re.search(r"\bfragments?\b", bare, re.I) else []
    def terms(texts: list[str]) -> list[str]:
        found = [clean(re.sub(r"\bfragments?\b", "", t, flags=re.I) if fragment else t) for t in texts]
        return [t for t in found if t and not OPEN.match(t)]
    if OR.search(bare):
        return "choice", fragment, terms(OR.split(bare)), "rule"
    if MARK.search(bare):
        return "statement", fragment, terms([bare]), "rule"
    return D, [clean(bare)], [], "rule"


def grade(value: str) -> str:
    """The museum's own word: "probably" is stronger than "possibly"; a bare "or" says neither."""
    if re.search(r"probabl|likely|presumabl|seemingly|apparently", value, re.I):
        return "probably"
    return "possibly" if MARK.search(value) else "or"


def load(pattern: str) -> list[dict]:
    return [json.load(open(f)) for f in sorted(glob.glob(pattern))]


def values() -> Counter:
    """(source, field, wording) -> objects, for doubtful wordings only."""
    found: Counter = Counter()

    def add(source: str, field: str, value: object) -> None:
        text = plain(value) if value else ""
        if text and (MARK.search(text) or OR.search(text) or UNKNOWN.search(text)):
            found[source, field, text] += 1

    for page in load("data/ham/objects/*.json"):
        for r in page["records"]:
            for field, key in (("culture", "culture"), ("material", "medium"), ("technique", "technique"),
                               ("object type", "classification"), ("period", "period"), ("date", "dated")):
                add("ham", field, r.get(key))
            for w in r.get("worktypes") or []:
                add("ham", "object type", w.get("worktype"))
            for p in r.get("places") or []:
                if p.get("type") == "Creation Place":
                    add("ham", "place", p.get("displayname"))
    for r in load("data/met/objects/*.json"):
        for field, key in (("culture", "culture"), ("material", "medium"), ("object type", "objectName"),
                           ("object type", "classification"), ("period", "period"), ("date", "objectDate")):
            add("met", field, r.get(key))
    for r in json.load(open(glob.glob("data/cleveland/objects/*.json")[0]))["data"]:
        add("cleveland", "culture", "; ".join(r["culture"]))
        for field, key in (("material", "technique"), ("object type", "type"), ("date", "creation_date"),
                           ("place", "find_spot")):
            add("cleveland", field, r.get(key))
    labels = {"Culture Statement": "culture", "Materials Description": "material", "Object Type": "object type",
              "Place Created": "place"}
    for r in load("data/getty/objects/*.json"):
        for x in r.get("referred_to_by", []):
            if x.get("_label") in labels:
                add("getty", labels[x["_label"]], x.get("content"))
        span = (r.get("produced_by") or {}).get("timespan") or {}
        for x in span.get("identified_by", []):
            add("getty", "date", x.get("content"))
    for name in "vases sculptures coins gems buildings sites".split():
        data = json.load(open(f"data/perseus/{name}.json"))
        for r in data if isinstance(data, list) else data.values():
            for field, key in (("culture", "culture"), ("material", "material"), ("technique", "technique"),
                               ("object type", "shape"), ("object type", "sculpture_type"),
                               ("object type", "category"), ("object type", "building_type"),
                               ("period", "period"),
                               ("date", "date_description"), ("place", "region")):
                add("perseus", field, r.get(key))
            for key in ("context", "findspot"):
                word = r.get(key + "_mod") or ""
                add("perseus", "place", f"{word} {r.get(key) or ''}" if MARK.search(word) else r.get(key))
    return found


CATEGORY = {"culture": "cultures", "material": "materials", "object type": "object_types"}

# --- makers -----------------------------------------------------------------------------------------
# First match wins. (class, pattern on the qualifier's wording)
CLASSES = [
    ("not a maker", r"restored by|issued|struck|minted|moneyer|ruler|reign|name of|portrait|head of|praefectus|time of|"
                    r"possibly under"),
    ("former", r"previous|former"),
    ("copy or after", r"\bcopy\b|\bafter\b|adaptation|original attributed|pose attributed"),
    ("in doubt", r"\?|possibl|probabl|perhaps|apparently|\bor\b"),
    ("literary evidence", r"literary|suggested"),
    ("near", r"\bnear\b"),
    ("manner or style", r"manner|\bstyle\b|influence"),
    ("workshop", r"workshop"),
    ("circle", r"circle"),
    ("school", r"school"),
    ("follower", r"follower|pupil"),
    ("related, close to", r"related|compared|recall|kinship|connected|associated|resembles|akin|close|not far"),
    ("member of a group", r"\ban? (painter|artist) (of|in)\b|group of|class of"),
    ("the maker", r""),
]


def qualifier_class(wording: str) -> str:
    return next(c for c, p in CLASSES if re.search(p, wording, re.I))


def makers() -> Counter:
    """(source, wording) -> attributions. Wording: what the museum puts around the name."""
    found: Counter = Counter()
    for r in load("data/met/objects/*.json"):
        if not r.get("artistDisplayName"):
            continue
        suffix = r.get("artistSuffix") or ""
        doubt = " + ?" if "?" in suffix or "possibly" in suffix else " + or" if OR.search(suffix) else ""
        # "père, 1911 or early 1912" is a date
        found["met", (r.get("artistPrefix") or "(none)") + ("" if "1911" in suffix else doubt)] += 1
    for page in load("data/ham/objects/*.json"):
        for r in page["records"]:
            for p in r.get("people") or []:
                if p["role"] in ("Artist", "Alternative attribution", "Previous attribution"):
                    either = " + or" if OR.search(p["name"]) else ""  # "Emile Gilliéron or son"
                    found["ham", (p.get("prefix") or "(none)") + either] += 1
    for r in json.load(open(glob.glob("data/cleveland/objects/*.json")[0]))["data"]:
        for c in r["creators"]:
            found["cleveland", c.get("qualifier") or "(none)"] += 1
    for r in load("data/getty/objects/*.json"):
        prod = r.get("produced_by") or {}
        for part in [prod, *(prod.get("part") or [])]:
            texts = {x.get("_label", "").split(") ")[-1]: x.get("content", "") for x in part.get("referred_to_by") or []}
            if "Name" in texts and texts["Name"] != "Unknown":
                suffix = " + or" if OR.search(texts.get("Name Suffix", "")) else ""
                found["getty", texts.get("Name Prefix", "(none)") + suffix] += 1
    for name in "vases sculptures coins gems".split():
        data = json.load(open(f"data/perseus/{name}.json"))
        for r in data if isinstance(data, list) else data.values():
            for role in ("painter", "potter", "sculptor"):
                if r.get(role):
                    wording = (r.get(role + "_mod") or "(none)").strip()
                    either = " + or" if OR.search(r[role]) else " + ?" if MARK.search(r[role]) else ""
                    found[f"perseus {role}", wording + either] += 1
    return found


def main() -> None:
    rows, totals = [], defaultdict(Counter)
    for (source, field, value), n in values().items():
        kind, certain, doubtful, by = kind_of(value, field)
        category = CATEGORY.get(field)

        def aat(term: str) -> str:
            uri = get_aat_uri(linkable(term), category=category) if category else None
            return uri.rsplit("/", 1)[-1] if uri else ""
        rows.append([source, field, value, n, kind, grade(value) if kind != "unknown" else "", " | ".join(certain),
                     " | ".join(sorted({aat(t) for t in certain} - {""})), " | ".join(doubtful),
                     " | ".join(dict.fromkeys(filter(None, map(aat, doubtful)))), by])
        totals[source, field][kind] += n
    rows.sort(key=lambda r: (r[0], r[1], r[4], -r[3], r[2]))
    with open(HERE / "doubtful_values.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow("source field value objects kind word certain certain_aat doubtful doubtful_aat sorted_by".split())
        w.writerows(rows)
    for key, c in sorted(totals.items()):
        print(*key, dict(c), sep=" | ")

    found, by_class = makers(), defaultdict(Counter)
    with open(HERE / "maker_qualifiers.csv", "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow("source wording attributions class".split())
        for (source, wording), n in sorted(found.items(), key=lambda x: (x[0][0], -x[1], x[0][1])):
            w.writerow([source, wording, n, qualifier_class(wording)])
            by_class[qualifier_class(wording)][source] += n
    for cls, c in by_class.items():
        print(cls, dict(c), sep=" | ")


if __name__ == "__main__":
    main()
