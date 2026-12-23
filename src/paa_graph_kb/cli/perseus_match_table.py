"""
Build the Perseus match table: one target object for each Perseus record (track-a/perseus-match-table).

    python -m paa_graph_kb.cli.perseus_match_table --register /path/to/paa_xml/artifact_ids.csv

The design is in docs/perseus_remodel_spec/README.org ("Matching", "When PAAP names an object"). Holder and
accession number make a match; the Beazley number from the museum's own number field confirms it or sends it
to review; a Dewing coin's weight does the same. A record in review keeps a PAAP object as its target, so
that its commentary is not held back.

Decisions made by hand are in matches/perseus_decisions.csv, which is read here and never written. A row there
with the id_case "review" decides nothing: it stops a match that the rules make and the evidence denies. Where two
records describe one object, a "paap-id" row may give the other record's aa_ number as its target. The table,
matches/perseus_matches.csv, is generated: edit the decisions and run this again. Same inputs, same file.
Decisions go by the old aa_ number, so that they still hold if the series of the ids changes.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from paa_graph_kb.harvesters.cleveland_harvester import _BAPD
from paa_graph_kb.vocabularies.external_iris import (
    cleveland_object_iri,
    getty_object_iri,
    ham_object_iri,
    met_object_iri,
)

COLUMNS = ["id", "old_id", "type", "name", "target", "id_case", "object_status", "holder", "object_number",
           "basis", "beazley_check", "match_status", "candidates", "note"]
DECISION_COLUMNS = ["old_id", "name", "id_case", "target", "object_status", "reason", "decided_by", "date"]
ID_CASES = ("museum-record", "museum-id", "paap-id")
REVIEW = "review"  # in the decisions only, in place of an id_case
ID_PREFIX = "Perseus:artifact:"

HAM, MET, GETTY, CLEVELAND, DEWING = "ham", "met", "getty", "cleveland", "dewing"
# Perseus "collection" -> where to look, and the word before the number in the record's name
HOLDERS = {
    "Cambridge, Harvard University Art Museums": (HAM, "Harvard"),
    "New York, Metropolitan Museum of Art": (MET, "New York"),
    "Malibu, The J. Paul Getty Museum": (GETTY, "Malibu"),
    "Cleveland Museum of Art": (CLEVELAND, "Cleveland"),
    "Arthur S. Dewing Collection": (DEWING, "Dewing"),
}
WEIGHT_TOLERANCE = Decimal("0.03")  # grams


@dataclass(frozen=True)
class MuseumObject:
    iri: str
    number: str
    former_numbers: tuple[str, ...] = ()
    beazley: frozenset[str] = frozenset()
    weight: Optional[Decimal] = None
    note: str = ""


@dataclass(frozen=True)
class Match:
    candidates: list[MuseumObject] = field(default_factory=list)
    basis: str = ""
    beazley_check: str = ""
    problem: str = ""  # why a person must look; empty when the match is automatic


# --- numbers ------------------------------------------------------------------------------------------

_PART_LETTERS = re.compile(r"^(.*\d)\.?([a-z](?:[-.,&]*[a-z])*)$")


def normalise(number: str) -> str:
    return re.sub(r"\s+", "", number).lower().replace("–", "-")


def split_parts(number: str) -> tuple[str, frozenset[str]]:
    """'1925.30.39.A-B' -> ('1925.30.39', {a, b}); '15.533d & e' -> ('15.533', {d, e})."""
    m = _PART_LETTERS.match(normalise(number))
    if not m:
        return normalise(number), frozenset()
    letters: set[str] = set()
    for first, last in re.findall(r"([a-z])(?:-([a-z]))?", m.group(2)):
        letters.update(chr(c) for c in range(ord(first), ord(last or first) + 1))
    return m.group(1), frozenset(letters)


def cleveland_forms(number: str) -> list[str]:
    """Perseus shortens the year: 26.549 is 1926.549, and the old number 508.15 is 508.1915."""
    if re.match(r"\d\d\.", number):
        return [f"19{number}", number]
    if m := re.match(r"(\d{3,}\.)(\d\d)$", number):
        return [number, f"{m.group(1)}19{m.group(2)}"]
    return [number]


class Museum:
    """A museum's harvested objects, by object number."""

    def __init__(self, objects: Iterable[MuseumObject]) -> None:
        self.current: dict[str, list[MuseumObject]] = defaultdict(list)
        self.former: dict[str, list[tuple[str, MuseumObject]]] = defaultdict(list)
        self.iris = {o.iri: o for o in objects}  # a cache can hold one object several times
        for obj in sorted(self.iris.values(), key=lambda o: (normalise(o.number), o.iri)):
            self.current[split_parts(obj.number)[0]].append(obj)
            for former in obj.former_numbers:
                self.former[split_parts(former)[0]].append((former, obj))

    def find(self, forms: list[str]) -> tuple[list[MuseumObject], str, str]:
        """(candidates, basis, problem) for a number, given in every form it may take. The nearest wins."""
        split = [split_parts(form) for form in forms]
        for form, (base, parts) in zip(forms, split):
            if exact := [o for o in self.current.get(base, []) if split_parts(o.number)[1] == parts]:
                same = normalise(exact[0].number) == normalise(form)
                return exact, "accession number" if same else "accession number and part letters", ""
        for base, parts in split:
            if former := [(n, o) for n, o in self.former.get(base, []) if split_parts(n)[1] == parts]:
                return [o for _, o in former], f"former number {former[0][0]}", ""
        for base, parts in split:
            if same_base := self.current.get(base, []):
                # Letters on one side only: "1925.30.39" is "1925.30.39.A-B". Different letters: not the same part.
                differ = parts and any(split_parts(o.number)[1] for o in same_base)
                return same_base, "accession number without part letters", "Part letters differ" if differ else ""
        return [], "", ""


# --- museum caches ------------------------------------------------------------------------------------

def _json_files(directory: Path) -> Iterator[Any]:
    files = sorted(directory.glob("*.json"))
    if not files:
        raise SystemExit(f"No cached objects in {directory}")
    for f in files:
        yield json.loads(f.read_bytes())


def grams(text: Optional[str]) -> Optional[Decimal]:
    m = re.search(r"\d+(?:\.\d+)?|\.\d+", text or "")
    return Decimal(m.group()) if m and Decimal(m.group()) else None


def ham_objects(directory: Path) -> Iterator[MuseumObject]:
    for data in _json_files(directory):
        for r in data["records"] if "records" in data else [data]:
            _, _, beazley = (r.get("standardreferencenumber") or "").partition("Beazley Archive")
            is_coin = r.get("classification") == "Coins"
            yield MuseumObject(ham_object_iri(r.get("objectid") or r["id"]), r["objectnumber"],
                               beazley=frozenset(re.findall(r"\d+", beazley)),
                               weight=grams(r.get("dimensions")) if is_coin else None)


def met_objects(directory: Path) -> Iterator[MuseumObject]:
    for r in _json_files(directory):
        yield MuseumObject(met_object_iri(r["objectID"]), r["accessionNumber"])


def getty_objects(directory: Path) -> Iterator[MuseumObject]:
    for r in _json_files(directory):
        if r["type"] != "HumanMadeObject":
            continue
        number = next(i["content"] for i in r["identified_by"] if i.get("_label") == "Accession Number")
        yield MuseumObject(getty_object_iri(r["id"].rsplit("/", 1)[1]), number,
                           note="Deaccessioned by the Getty, which keeps its record" if "_deaccessioned" in r else "")


def cleveland_objects(directory: Path) -> Iterator[MuseumObject]:
    for data in _json_files(directory):
        for r in data["data"]:
            beazley = {n for c in r["citations"] or [] for n in _BAPD.findall(c.get("page_number") or "")}
            yield MuseumObject(cleveland_object_iri(r["accession_number"]), r["accession_number"],
                               tuple(r["former_accession_numbers"] or ()), frozenset(beazley))


def load_museums(data_dir: Path) -> dict[str, Museum]:
    readers = {HAM: ham_objects, MET: met_objects, GETTY: getty_objects, CLEVELAND: cleveland_objects}
    return {name: Museum(read(data_dir / name / "objects")) for name, read in readers.items()}


# --- matching -----------------------------------------------------------------------------------------

def match(record: dict[str, Any], museums: dict[str, Museum]) -> Optional[Match]:
    """The museum objects this record may be about; None if its holder is not harvested."""
    if record.get("collection") not in HOLDERS:
        return None
    source, prefix = HOLDERS[record["collection"]]
    number = record["name"].removeprefix(prefix).strip()
    if source == DEWING:
        return match_dewing(record, number, museums[HAM])
    candidates, basis, problem = museums[source].find(cleveland_forms(number) if source == CLEVELAND else [number])
    if not candidates:
        return Match(problem="No object with this number in the museum's harvested records")
    if len(candidates) > 1:
        return Match(candidates, basis, "", f"{len(candidates)} candidates")
    ours, theirs = record.get("beazley_number"), candidates[0].beazley
    if not ours or not theirs:
        return Match(candidates, basis, "not in both", problem)
    if ours in theirs:
        return Match(candidates, basis, "agrees", problem)
    return Match(candidates, basis, "contradicts",
                 f"Beazley number {ours} in Perseus, {', '.join(sorted(theirs))} at the museum")


def match_dewing(record: dict[str, Any], number: str, ham: Museum) -> Match:
    """HAM holds the Dewing coins on loan and numbers "Dewing N" as 1.1965.N."""
    candidates, _, _ = ham.find([f"1.1965.{number}"])
    if not candidates:
        return Match(problem=f"No object numbered 1.1965.{number} in the harvested HAM records")
    ours, theirs = grams(record.get("actual_weight")), candidates[0].weight
    if ours is not None and theirs is not None and abs(ours - theirs) <= WEIGHT_TOLERANCE:
        return Match(candidates, "Dewing number and weight", "not in both")
    weights = [f"{w} g" if w is not None else "no weight" for w in (ours, theirs)]
    return Match(candidates, "Dewing number", "not in both", f"Weight: {weights[0]} in Perseus, {weights[1]} at HAM")


def same_shape(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """'Squat lekythos' and 'Lekythos' are the same shape here."""
    shapes = [(r.get("shape") or "").lower().split()[-1:] for r in (a, b)]
    return bool(shapes[0]) and shapes[0] == shapes[1]


# --- the table ----------------------------------------------------------------------------------------

def paap_iri(artifact_id: str, record_type: str) -> str:
    kind = {"Building": "building", "Site": "place"}.get(record_type, "object")
    return f"https://aa.perseus.org/id/{kind}/{artifact_id.removeprefix(ID_PREFIX)}"


def join_notes(*notes: str) -> str:
    return ". ".join(n.rstrip(".") for n in notes if n)


def build_rows(register: list[dict[str, str]], records: list[dict[str, Any]], museums: dict[str, Museum],
               decisions: dict[str, dict[str, str]], sculptures: dict[str, dict[str, str]]) -> list[dict[str, str]]:
    records_by_id = {r["id"]: r for r in records}
    listed = {(e["old_id"], e["type"], e["name"]) for e in register}
    # The register collapses whitespace in names; one Perseus name has a space at its end.
    if len(register) != len(records) or listed != {(r["id"], r["type"], " ".join(r["name"].split())) for r in records}:
        raise ValueError("The register and the Perseus records do not list the same artifacts")
    unknown = set(decisions) - set(records_by_id)
    if unknown:
        raise ValueError(f"Decisions for records that do not exist: {sorted(unknown)}")

    entries = {e["old_id"]: e for e in register}
    matches = {e["old_id"]: match(records_by_id[e["old_id"]], museums) for e in register}
    pair_notes = flag_shared_beazley_numbers(records, matches)
    rows = []
    for entry in register:
        record, found = records_by_id[entry["old_id"]], matches[entry["old_id"]]
        row = dict.fromkeys(COLUMNS, "") | {
            **entry, "target": paap_iri(entry["id"], entry["type"]), "id_case": "paap-id",
            "holder": record.get("collection") or "", "match_status": "no candidate"}
        pair_note = pair_notes.get(entry["old_id"], "")
        if entry["type"] in ("Building", "Site"):
            row |= {"object_status": "permanent", "basis": entry["type"].lower()}
        elif found is None:
            sculpture = sculptures.get(entry["old_id"])
            row |= {"object_status": sculpture["proposed"] if sculpture else "provisional",
                    "basis": "holder not harvested" if row["holder"] else "no holder named",
                    "note": join_notes(sculpture["category"] if sculpture else "", pair_note)}
        else:
            row |= {"basis": found.basis or "no number found", "beazley_check": found.beazley_check}
            if found.problem:
                row |= {"object_status": "provisional", "match_status": "review",
                        "note": join_notes(found.problem, pair_note)}
            else:
                obj = found.candidates[0]
                row |= {"target": obj.iri, "id_case": "museum-record", "object_number": obj.number,
                        "match_status": "automatic", "note": join_notes(obj.note, pair_note)}
            if found.problem:
                row["candidates"] = list_candidates(found)
        if pair_note.startswith("Perhaps the same object"):
            row["match_status"] = "review"
        if entry["old_id"] in decisions:
            row |= decided(decisions[entry["old_id"]], entry, entries, museums, found)
        rows.append(row)
    check_shared_objects(rows, decisions, entries)
    say_shared_targets(rows)
    return rows


def flag_shared_beazley_numbers(records: list[dict[str, Any]], matches: dict[str, Optional[Match]]) -> dict[str, str]:
    """Records with one Beazley number are perhaps one object, unless shape or museum tells them apart."""
    by_number: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in records:
        if r.get("beazley_number"):
            by_number[r["beazley_number"]].append(r)
    notes: dict[str, list[str]] = defaultdict(list)
    for number, sharing in by_number.items():
        for a in sharing:
            for b in sharing:
                if a is b:
                    continue
                ma, mb = matches[a["id"]], matches[b["id"]]
                apart = (ma and mb and not ma.problem and not mb.problem
                         and ma.candidates[0].iri != mb.candidates[0].iri)
                verdict = "Perhaps the same object as" if same_shape(a, b) and not apart else "Not the same object as"
                notes[a["id"]].append(f"{verdict} {b['id']} ({b['name']}), which has the same Beazley number {number}")
    return {k: join_notes(*v) for k, v in notes.items()}


def list_candidates(found: Optional[Match]) -> str:
    return " | ".join(f"{o.number} {o.iri}" for o in found.candidates) if found else ""


def decided(decision: dict[str, str], entry: dict[str, str], entries: dict[str, dict[str, str]],
            museums: dict[str, Museum], found: Optional[Match]) -> dict[str, str]:
    """The columns a decision sets. It overrides whatever the rules found."""
    where = f"Decision for {entry['old_id']}"
    if decision["name"] != entry["name"]:
        raise ValueError(f"{where}: the register calls it {entry['name']!r}, not {decision['name']!r}")
    if not (decision["reason"] and decision["decided_by"] and decision["date"]):
        raise ValueError(f"{where}: reason, decided_by and date are required")
    case, target = decision["id_case"], decision["target"]
    note = f"{decision['reason'].rstrip('.')}. {decision['decided_by']}, {decision['date']}"
    if case == REVIEW:
        if target or decision["object_status"]:
            raise ValueError(f"{where}: a row for review has no target and no object_status")
        return {"target": paap_iri(entry["id"], entry["type"]), "id_case": "paap-id", "object_status": "provisional",
                "object_number": "", "match_status": "review", "candidates": list_candidates(found), "note": note}
    if case not in ID_CASES:
        raise ValueError(f"{where}: id_case must be one of {', '.join((*ID_CASES, REVIEW))}")
    if case != "paap-id" and not target:
        raise ValueError(f"{where}: give a target for a museum's object")
    other = entries.get(target) if case == "paap-id" else None
    if case == "paap-id" and target and (other is None or target == entry["old_id"]):
        raise ValueError(f"{where}: a PAAP object's target is empty, or the old_id of another record")
    if (case == "paap-id") != (decision["object_status"] in ("provisional", "permanent")):
        raise ValueError(f"{where}: object_status is provisional or permanent for a PAAP object, else empty")
    if other:
        target = paap_iri(other["id"], other["type"])
    harvested = next((m.iris[target] for m in museums.values() if target in m.iris), None)
    if (case == "museum-record") != (harvested is not None):
        raise ValueError(f"{where}: {target or 'the target'} is {'' if harvested else 'not '}a harvested object")
    return {
        "target": target or paap_iri(entry["id"], entry["type"]), "id_case": case,
        "object_status": decision["object_status"], "object_number": harvested.number if harvested else "",
        "basis": "decision", "beazley_check": "", "match_status": "decided", "candidates": "",
        "note": note,
    }


def check_shared_objects(rows: list[dict[str, str]], decisions: dict[str, dict[str, str]],
                         entries: dict[str, dict[str, str]]) -> None:
    """A record may share only a PAAP object that the other record itself targets: no chains, nothing undescribed."""
    by_old = {e["old_id"]: row for e, row in zip(entries.values(), rows)}
    for old_id, decision in decisions.items():
        other = decision["target"]
        if decision["id_case"] != "paap-id" or not other:
            continue
        row, theirs, entry = by_old[old_id], by_old[other], entries[other]
        if theirs["target"] != paap_iri(entry["id"], entry["type"]):
            raise ValueError(f"Decision for {old_id}: {other} does not have its own PAAP object as its target")
        if theirs["object_status"] != row["object_status"]:
            raise ValueError(f"Decision for {old_id}: one object, but {other} is {theirs['object_status']}")


def say_shared_targets(rows: list[dict[str, str]]) -> None:
    by_target = defaultdict(list)
    for row in rows:
        by_target[row["target"]].append(row)
    for sharing in by_target.values():
        for row in sharing:
            others = ", ".join(f"{o['old_id']} ({o['name']})" for o in sharing if o is not row)
            if others:
                row["note"] = join_notes(row["note"], f"Same target as {others}")


# --- files --------------------------------------------------------------------------------------------

def read_csv(path: Path, columns: Optional[list[str]] = None) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if columns and reader.fieldnames != columns:
            raise ValueError(f"{path}: expected the columns {', '.join(columns)}")
        return list(reader)


def by_old_id(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    repeated = [i for i, n in Counter(r["old_id"] for r in rows).items() if n > 1]
    if repeated:
        raise ValueError(f"More than one row for {', '.join(repeated)}")
    return {r["old_id"]: r for r in rows}


def write_table(rows: list[dict[str, str]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summary(rows: list[dict[str, str]]) -> str:
    def kind(row: dict[str, str]) -> str:
        if row["type"] in ("Building", "Site"):
            return row["type"].lower()
        if row["id_case"] != "paap-id":
            return row["id_case"].replace("-", " ")
        return "PAAP object, holder named" if row["holder"] else "PAAP object, no holder"
    lines = []
    for counts in (Counter(map(kind, rows)), Counter(r["match_status"] for r in rows)):
        lines += [f"{n:6,}  {name}" for name, n in counts.most_common()] + [""]
    return "\n".join(lines + [f"{len(rows):6,}  total"])


def main() -> None:
    ap = argparse.ArgumentParser(description="Build the Perseus match table.")
    ap.add_argument("--register", type=Path, required=True, help="artifact_ids.csv in paa_xml")
    ap.add_argument("--records", type=Path, default=Path("data/perseus/objects.json"))
    ap.add_argument("--data-dir", type=Path, default=Path("data"), help="holds ham, met, getty, cleveland/objects")
    ap.add_argument("--decisions", type=Path, default=Path("matches/perseus_decisions.csv"))
    ap.add_argument("--sculptures", type=Path,
                    default=Path("docs/perseus_remodel_spec/sculptures_without_holder.csv"))
    ap.add_argument("--out", type=Path, default=Path("matches/perseus_matches.csv"))
    args = ap.parse_args()

    rows = build_rows(
        read_csv(args.register, ["id", "type", "name", "old_id"]),
        json.loads(args.records.read_text(encoding="utf-8")),
        load_museums(args.data_dir),
        by_old_id(read_csv(args.decisions, DECISION_COLUMNS)),
        by_old_id(read_csv(args.sculptures)),
    )
    write_table(rows, args.out)
    print(summary(rows))


if __name__ == "__main__":
    main()
