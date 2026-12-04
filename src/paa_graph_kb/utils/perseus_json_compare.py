"""
Compare regenerated Perseus JSON with the old JSON and the original XML.

Verification for track-a/perseus-json-encoding: prints an org report of
- non-ASCII characters per field: expected from the XML's entity
  references vs found in the new objects.json and in the old one;
- every difference between old and new objects.json, per-type files and
  images.json, classified;
- the objects' image lists, old vs new.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from paa_graph_kb.cli.perseus_xml_to_json import (
    ARTIFACT_GLOB,
    _ws,
    read_artifacts,
    type_file,
)
from paa_graph_kb.utils.perseus_entities import XML_BUILTINS, entity_value

_REF = re.compile(r"&(#x[0-9A-Fa-f]+|#[0-9]+|[A-Za-z][A-Za-z0-9._-]*);")


def _non_ascii(text: str) -> int:
    return sum(1 for ch in text if ord(ch) > 127)


def expected_non_ascii(text: str) -> int:
    """Non-ASCII characters the entity references in raw field text stand for."""
    n = _non_ascii(text)
    while True:  # second-level references: &amp;uuml; -> &uuml;
        unescaped = text.replace("&amp;", "&")
        if unescaped == text:
            break
        text = unescaped
    for m in _REF.finditer(text):
        name = m.group(1)
        if name.startswith("#x"):
            n += int(name[2:], 16) > 127
        elif name.startswith("#"):
            n += int(name[1:]) > 127
        elif name not in XML_BUILTINS:
            n += _non_ascii(entity_value(name) or "")
    return n


def raw_fields(xml_dir: Path) -> Counter[str]:
    """Expected non-ASCII count per field, from the raw XML text."""
    counts: Counter[str] = Counter()
    field = re.compile(r"<([A-Za-z_]+)>([^<]*)</\1>")
    for path in sorted(xml_dir.glob(ARTIFACT_GLOB)):
        for m in field.finditer(path.read_text(encoding="utf-8")):
            counts[m.group(1)] += expected_non_ascii(m.group(2))
    return counts


def fold(text: Any) -> Any:
    """
    Image text with the old "entities resolved" copy's damage folded away.

    That copy wrote U+1DD7 for c-cedilla, plain e and i for e-macron and
    i-umlaut, and left some entities unresolved; fold both sides to ASCII
    base letters and drop leftover references.
    """
    if not isinstance(text, str):
        return text
    text = re.sub(r"&[A-Za-z][A-Za-z0-9._-]*;", "", text.replace("\u1dd7", "c"))
    text = unicodedata.normalize("NFKD", text)
    return _ws("".join(ch for ch in text if ord(ch) < 128))


def classify(old: Any, new: Any, lossy: Any = None) -> str:
    """
    identical / whitespace only / characters / other.

    With ``lossy`` (the XML with the old conversion's entity loss
    simulated), "characters" means the old value is exactly that, so the
    change is restored characters; without it, equal after fold().
    """
    if old == new:
        return "identical"
    if isinstance(old, str) and isinstance(new, str) and _ws(old) == _ws(new):
        return "whitespace only"
    if lossy is not None:
        same = _ws(old) == _ws(lossy) if isinstance(old, str) and isinstance(lossy, str) else old == lossy
        return "characters" if same else "other"
    old_l = old if isinstance(old, list) else [old]
    new_l = new if isinstance(new, list) else [new]
    return "characters" if [fold(x) for x in old_l] == [fold(x) for x in new_l] else "other"


def _load(path: Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _ids(images: Any) -> list[str]:
    if images is None:
        return []
    return [i["id"].strip() for i in (images if isinstance(images, list) else [images])]


def compare_records(
    old: list[dict[str, Any]],
    new: list[dict[str, Any]],
    skip: tuple[str, ...],
    lossy: dict[str, dict[str, Any]] | None = None,
) -> tuple[Counter[tuple[str, str]], list[str]]:
    """Per (field, class) counts; and the 'other' differences, described."""
    old_by_id = {r["id"].strip(): r for r in old}
    counts: Counter[tuple[str, str]] = Counter()
    others: list[str] = []
    for rec in new:
        o = old_by_id.get(rec["id"])
        if o is None:
            others.append(f"{rec['id']}: not in old")
            continue
        for k in sorted(set(o) | set(rec)):
            if k in skip:
                continue
            lossy_v = lossy[rec["id"]].get(k) if lossy is not None else None
            cls = classify(o.get(k), rec.get(k), lossy_v) if lossy is not None else classify(
                o.get(k), rec.get(k)
            )
            counts[(k, cls)] += 1
            if cls == "other":
                others.append(f"{rec['id']} {k}: {o.get(k)!r:.80} -> {rec.get(k)!r:.80}")
    for rid in set(old_by_id) - {r["id"] for r in new}:
        others.append(f"{rid}: only in old")
    return counts, others


def org_table(counts: Counter[tuple[str, str]]) -> list[str]:
    classes = sorted({c for _, c in counts})
    lines = ["| field | " + " | ".join(classes) + " |", "|-"]
    for field in sorted({f for f, _ in counts}):
        row = [str(counts.get((field, c), "")) for c in classes]
        if any(counts.get((field, c)) for c in classes if c != "identical"):
            lines.append(f"| {field} | " + " | ".join(row) + " |")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--xml-dir", type=Path, required=True)
    parser.add_argument("--old-dir", type=Path, required=True, help="The old JSON")
    parser.add_argument("--new-dir", type=Path, required=True, help="The regenerated JSON")
    args = parser.parse_args()

    old_objs = _load(args.old_dir / "objects.json")
    new_objs = _load(args.new_dir / "objects.json")
    out: list[str] = []

    out += ["* Non-ASCII characters per field (objects.json)", ""]
    expected = raw_fields(args.xml_dir)
    found_new: Counter[str] = Counter()
    found_old: Counter[str] = Counter()
    for objs, found in ((new_objs, found_new), (old_objs, found_old)):
        for rec in objs:
            for k, v in rec.items():
                if isinstance(v, str):
                    found[k] += _non_ascii(v)
    out += ["| field | XML | new | old |", "|-"]
    for k in sorted(expected, key=lambda k: -expected[k]):
        if expected[k] or found_new[k] or found_old[k]:
            flag = "" if expected[k] == found_new[k] else " (!)"
            out.append(f"| {k} | {expected[k]} | {found_new[k]}{flag} | {found_old[k]} |")
    tot = (sum(expected.values()), sum(found_new.values()), sum(found_old.values()))
    out += [f"| total | {tot[0]} | {tot[1]} | {tot[2]} |", ""]

    out += ["* objects.json, field by field", ""]
    lossy = read_artifacts(args.xml_dir, lossy=True)
    lossy_by_id = {r["id"]: r for r in lossy}
    counts, others = compare_records(old_objs, new_objs, skip=("image",), lossy=lossy_by_id)
    out += [f"{sum(counts.values())} field values compared; fields with any change:", ""]
    out += org_table(counts) + [""]
    out += [f"Other differences: {len(others)}", ""] + [f"- {o}" for o in others[:100]] + [""]

    exact = sum(
        1
        for r in old_objs
        if all(
            _ws(v) == _ws(lossy_by_id[r["id"]].get(k) or "") if isinstance(v, str)
            else v == lossy_by_id[r["id"]].get(k)
            for k, v in r.items()
            if k not in ("id", "image")
        )
    )
    out += [
        f"Old records equal to the XML with entities dropped (whitespace-normalized): "
        f"{exact} of {len(old_objs)}.",
        "",
    ]

    out += ["* objects.json, image lists", ""]
    old_by_id = {r["id"]: r for r in old_objs}
    same = 0
    img_diffs = []
    for rec in new_objs:
        a, b = _ids(old_by_id[rec["id"]].get("image")), _ids(rec.get("image"))
        if a == b:
            same += 1
        else:
            img_diffs.append(
                f"{rec['id']} {rec['name']!r}: {len(a)} -> {len(b)} images"
                f" (+{len(set(b) - set(a))}, -{len(set(a) - set(b))})"
            )
    out += [f"Same image ids, same order: {same} of {len(new_objs)}.", ""]
    out += [f"- {d}" for d in img_diffs] + [""]

    out += ["* Per-type files", ""]
    for obj_type in sorted({r["type"] for r in new_objs}):
        name = type_file(obj_type)
        c, o = compare_records(_load(args.old_dir / name), _load(args.new_dir / name), skip=(), lossy=lossy_by_id)
        changed = Counter(cls for (_, cls), n in c.items() for _ in range(n))
        out.append(f"- {name}: {dict(sorted(changed.items()))}; other: {len(o)}")
        out += [f"  - {x}" for x in o[:20]]
    out.append("")

    out += ["* images.json", ""]
    old_imgs = _load(args.old_dir / "images.json")
    new_imgs = _load(args.new_dir / "images.json")
    out.append(
        f"{len(old_imgs)} old, {len(new_imgs)} new; same id set: "
        f"{ {i['id'] for i in old_imgs} == {i['id'] for i in new_imgs} }; "
        f"same order: {[i['id'] for i in old_imgs] == [i['id'] for i in new_imgs]}."
    )
    out.append("")
    counts, others = compare_records(old_imgs, new_imgs, skip=())
    out += org_table(counts) + [""]
    out += [f"Other differences: {len(others)}", ""] + [f"- {o}" for o in others[:100]]
    print("\n".join(out))


if __name__ == "__main__":
    main()
