"""What each rule does to the AAT links of doubtful values (forum: track-a/uncertain-assertions).

    PAA_AAT_TABLES=../paa_vocabularies/aat python docs/uncertain_assertions/effect.py

Run count_values.py first. Compares today's links, the shared rule (linkable, on the whole wording) and the three
kinds of doubt. "Wrong": a plain link to something that the museum only thinks possible. Analysis only.
"""
import csv
import glob
import json
import re
from collections import Counter, defaultdict

from count_values import CATEGORY, HERE, get_aat_uri, linkable, load, plain


def aat(term: str, field: str) -> str:
    return (get_aat_uri(term, category=CATEGORY[field]) or "").rsplit("/", 1)[-1]


def links():
    """(source, field, wording, today's link)"""
    for page in load("data/ham/objects/*.json"):
        for r in page["records"]:
            for field, key in (("culture", "culture"), ("material", "medium")):
                if r.get(key):
                    yield "ham", field, r[key], aat(linkable(r[key]), field)
    for r in load("data/met/objects/*.json"):  # the Met harvester has no rule, and reads a culture up to the comma
        for field, key in (("culture", "culture"), ("material", "medium"), ("object type", "objectName")):
            if r.get(key):
                yield "met", field, r[key], aat(r[key].split(",")[0] if key == "culture" else r[key], field)
    for r in json.load(open(glob.glob("data/cleveland/objects/*.json")[0]))["data"]:
        culture = "; ".join(r["culture"])
        if culture:
            refused = r["type"] == "Forgery" or re.search(r"forgery|\bstyle\b", culture, re.I)
            yield "cleveland", "culture", culture, "" if refused else aat(linkable(culture), "culture")
        if r.get("technique"):
            yield "cleveland", "material", r["technique"], aat(linkable(r["technique"]), "material")


def main() -> None:
    with open(HERE / "doubtful_values.csv") as f:
        doubtful = {(r["source"], r["field"], r["value"]): r for r in csv.DictReader(f)}
    totals: dict[tuple, Counter] = defaultdict(Counter)
    for source, field, value, today in links():
        shared = aat(linkable(plain(value)), field)
        r = doubtful.get((source, field, plain(value)))
        if not r:
            totals[source, field, "no doubt"]["right links the shared rule would drop"] += bool(today) and not shared
            continue
        certain, possible = (set(r[c].split(" | ")) - {""} for c in ("certain_aat", "doubtful_aat"))
        totals[source, field, r["kind"]].update({
            "objects": 1, "today": bool(today), "today wrong": bool(today) and today not in certain,
            "shared rule": bool(shared), "shared rule wrong": bool(shared) and shared not in certain,
            "three kinds, objects with a plain link": bool(certain), "reified statements": len(possible)})
    for key, c in sorted(totals.items()):
        print(*key, {k: v for k, v in c.items() if v}, sep=" | ")


if __name__ == "__main__":
    main()
