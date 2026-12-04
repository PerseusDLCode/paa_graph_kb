"""
Convert the original Perseus A&A XML to the JSON the staging loader reads.

Replaces the old, uncommitted conversion, which dropped every non-ASCII
character (docs/forum.org, track-a/perseus-json-encoding). Reads
``original/`` in a clone of PerseusDLCode/paa-xml -- never the top-level
"entities resolved" copies -- and writes, in the old files' shapes:

- ``objects.json``: every artifact record, all its fields (empty -> null),
  plus ``image``: the images whose ImageNames ``name`` is the artifact's
  name (one entry -> an object, several -> a list, none -> null);
- ``buildings.json`` ... ``vases.json``: the records of one type, without
  nulls or ``image``;
- ``images.json``: one entry per ArtifactImg record, with its names from
  ImageNames.

Ids. Perseus object IRIs hash ``aa_N``, so the ids must not change. The
old ids follow one rule: number the records from 1 across the
``*Artifact.xml`` files in file-name order, each file in document order.
The converter assigns ids by that rule; with ``--check-ids`` it also
matches every record to the old objects.json (by its content with the
old conversion's loss simulated) and stops unless each record matches
exactly one old record, with the same id.

Text is kept as in the originals: named entities resolved (see
utils/perseus_entities.py), also inside the escaped P4 markup of the
long fields; whitespace untouched. Greek is the exception: its Beta Code
is converted to Unicode (utils/perseus_betacode.py) before entities are
resolved, replacing the Beta Code (the XML keeps it).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any

from paa_graph_kb.utils.perseus_betacode import convert_greek_spans
from paa_graph_kb.utils.perseus_entities import XML_BUILTINS, resolve_entities

Record = dict[str, Any]

ARTIFACT_GLOB = "*Artifact.xml"
ARTIFACT_IMG_GLOB = "ArtifactImg*.xml"
IMAGE_NAMES_FILE = "ImageNames.xml"
IMAGE_PREFIX = "Perseus:image:"
NAME_FIELDS = ("name", "secondary_name", "tertiary_name")

_ENTITY = re.compile(r"&([A-Za-z][A-Za-z0-9._-]*);")


def _ws(text: str) -> str:
    return " ".join(text.split())


def _one_or_many(items: list[Any]) -> Any:
    """The old JSON's shape for repeated elements: null, one value, or a list."""
    if not items:
        return None
    return items[0] if len(items) == 1 else items


def drop_entities(text: str) -> str:
    """What the old conversion did: drop every entity but the XML built-ins."""
    return _ENTITY.sub(lambda m: m.group(0) if m.group(1) in XML_BUILTINS else "", text)


def read_records(path: Path, lossy: bool = False) -> list[Record]:
    """
    Parse one Perseus XML file into a list of {field: text or None}.

    Greek Beta Code is converted first, then entities are resolved before
    parsing, and again in each field (the escaped P4 markup carries its own
    entity references). With ``lossy``,
    simulate the old conversion instead (for matching to the old JSON).
    """
    raw = path.read_text(encoding="utf-8")
    if lossy:
        raw = drop_entities(raw)
    else:
        raw = resolve_entities(convert_greek_spans(raw), path.name, as_refs=True)
    root = ET.fromstring(raw.encode("utf-8"))
    records = []
    for elem in root:
        rec: Record = {}
        for child in elem:
            text = child.text or None
            if text is not None and not lossy:
                text = resolve_entities(text, f"{path.name}, <{child.tag}>")
            rec[child.tag] = text
        records.append(rec)
    return records


def read_artifacts(xml_dir: Path, lossy: bool = False) -> list[Record]:
    """All artifact records, with ids by the old rule (see module docstring)."""
    records: list[Record] = []
    for path in sorted(xml_dir.glob(ARTIFACT_GLOB)):
        records.extend(read_records(path, lossy))
    return [{"id": f"aa_{n}", **rec} for n, rec in enumerate(records, start=1)]


def image_id(archive_number: str) -> str:
    return archive_number.strip().removeprefix(IMAGE_PREFIX).strip()


def build_images(xml_dir: Path) -> tuple[list[Record], dict[str, list[str]]]:
    """
    images.json entries, and the image ids for each primary name.

    Returns (images, ids_by_name); names are whitespace-normalized.
    """
    # Names in the old order: every name of the image, then every
    # secondary_name, then every tertiary_name.
    names_by_id: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    ids_by_name: dict[str, list[str]] = defaultdict(list)
    for rec in read_records(xml_dir / IMAGE_NAMES_FILE):
        iid = image_id(rec["archive_number"])
        for field in NAME_FIELDS:
            if rec.get(field) and _ws(rec[field]):
                names_by_id[iid][field].append(_ws(rec[field]))
        if rec.get("name") and _ws(rec["name"]):
            ids_by_name[_ws(rec["name"])].append(iid)

    images = []
    for path in sorted(xml_dir.glob(ARTIFACT_IMG_GLOB)):
        for rec in read_records(path):
            iid = image_id(rec["archive_number"])
            images.append(
                {
                    "id": iid,
                    "archive_number": rec["archive_number"],
                    "name": _one_or_many(
                        [n for field in NAME_FIELDS for n in names_by_id[iid][field]]
                    ),
                    "caption": rec.get("caption"),
                    "credits": rec.get("credits"),
                }
            )
    return images, ids_by_name


def attach_images(
    objects: list[Record], images: list[Record], ids_by_name: dict[str, list[str]]
) -> None:
    """Add each object's ``image`` field: id, caption, credits per image."""
    by_id = {img["id"]: img for img in images}
    for obj in objects:
        entries = [
            {"id": iid, "caption": by_id[iid]["caption"], "credits": by_id[iid]["credits"]}
            for iid in ids_by_name.get(_ws(obj.get("name") or ""), [])
            if iid in by_id
        ]
        obj["image"] = _one_or_many(entries)


def check_ids(lossy: list[Record], old_objects: list[Record]) -> list[str]:
    """
    Match each record (old loss simulated) to exactly one old record.

    Compares every field but ``id`` and ``image``, whitespace-normalized
    (the old conversion re-wrapped long text). Returns the problems found;
    empty means every rule-assigned id equals the matched old id.
    """

    def key(rec: Record) -> str:
        fields = {
            k: _ws(v) if isinstance(v, str) else v
            for k, v in rec.items()
            if k not in ("id", "image") and v is not None
        }
        return json.dumps(fields, sort_keys=True)

    old_by_key: dict[str, list[str]] = defaultdict(list)
    for rec in old_objects:
        old_by_key[key(rec)].append(rec["id"])

    problems = []
    for rec in lossy:
        matches = old_by_key.get(key(rec), [])
        if len(matches) != 1:
            problems.append(f"{rec['id']} ({rec.get('name')}): {len(matches)} old matches")
        elif matches[0] != rec["id"]:
            problems.append(f"{rec['id']} ({rec.get('name')}): old id {matches[0]}")
    if len(lossy) != len(old_objects):
        problems.append(f"{len(lossy)} records, old JSON has {len(old_objects)}")
    return problems


def type_file(obj_type: str) -> str:
    return f"{obj_type.lower()}s.json"


def write_json(path: Path, data: Any) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--xml-dir", type=Path, required=True,
        help="original/ in a clone of PerseusDLCode/paa-xml",
    )
    parser.add_argument("--out-dir", type=Path, required=True, help="Where to write the JSON")
    parser.add_argument(
        "--check-ids", type=Path, metavar="OLD_OBJECTS_JSON",
        help="Stop unless every id matches the old objects.json",
    )
    args = parser.parse_args()

    if args.xml_dir.name != "original":
        print(f"❌ --xml-dir must be the original/ directory, not {args.xml_dir}", file=sys.stderr)
        return 1

    objects = read_artifacts(args.xml_dir)
    if args.check_ids:
        with open(args.check_ids, encoding="utf-8") as f:
            old = json.load(f)
        problems = check_ids(read_artifacts(args.xml_dir, lossy=True), old)
        if problems:
            print(f"❌ {len(problems)} records do not match the old ids:", file=sys.stderr)
            for p in problems[:50]:
                print(f"   {p}", file=sys.stderr)
            return 1
        print(f"✅ all {len(objects)} ids match {args.check_ids}")

    images, ids_by_name = build_images(args.xml_dir)
    attach_images(objects, images, ids_by_name)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_json(args.out_dir / "objects.json", objects)
    by_type: dict[str, list[Record]] = defaultdict(list)
    for obj in objects:
        by_type[obj["type"]].append(
            {k: v for k, v in obj.items() if v is not None and k != "image"}
        )
    for obj_type, records in by_type.items():
        write_json(args.out_dir / type_file(obj_type), records)
    write_json(args.out_dir / "images.json", images)
    print(
        f"✅ wrote {len(objects)} objects ({len(by_type)} types) and "
        f"{len(images)} images to {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
