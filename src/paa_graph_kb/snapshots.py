"""
Share harvest caches and built graphs through an rclone remote (process/harvest-snapshots).

    python -m paa_graph_kb.snapshots push --remote paabox:paa_data
    python -m paa_graph_kb.snapshots pull --remote paabox:paa_data [--snapshot PATH] [--force]

On the remote, each snapshot is a folder holding one archive, its SHA-256 and the list of what is in it:

    snapshots/<source>/<date of the newest cached file>/   a harvest cache
    builds/<date>-<git commit>/                            the files in graphs.toml and the load log
    LATEST.json                                            the newest of each

A folder is never overwritten: different content under the same name gets a suffix (-2, -3, ...).
LATEST.json only moves forward: to a later date, or to a new upload of the same date. A cache is dated by
its newest file; a build by its newest built file, not counting the build records and the load log.
A pull checks every folder before it writes anything. It refuses if a local file differs, or if a
harvest cache holds a file the snapshot lacks; --force overwrites the one and removes the other.
The load log travels with a build, but a pull only writes it where there is none, even with --force.
Hidden files are ignored.
Every snapshot pushed or pulled here is noted in data/snapshots.json, by the hash of its content.
The builds write beside each file what it was built from (<file>.built_from.json). These records travel with
a build, and the load log names the harvest from them (built_from).
Nothing is uploaded if a file holds an API key or other secret from the environment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from paa_graph_kb.graphdb.manifest import GraphSpec, load_manifest

CACHES = {
    "ham": "data/ham/objects",
    "met": "data/met/objects",
    "cleveland": "data/cleveland/objects",
    "getty": "data/getty/objects",
}
LOAD_LOG = "data/graphdb_load_log.jsonl"
KNOWN = "data/snapshots.json"  # snapshots pushed or pulled here: SHA-256 of CONTENTS -> folder on the remote
ARCHIVE, SUMS, CONTENTS, LATEST = "archive.tar.gz", "SHA256SUMS", "CONTENTS", "LATEST.json"
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.IGNORECASE)
# apikey=..., apikey%3D... and "apikey": "..."
KEY_IN_FILE = re.compile(rb'api_?key(?:(?:=|%3D)[A-Za-z0-9-]{8,}|"\s*:\s*"[^"]{8,}")', re.IGNORECASE)


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def rclone_failed(command: str, result: subprocess.CompletedProcess[str]) -> SystemExit:
    return SystemExit(f"rclone {command} failed: {result.stderr.strip()}")


def rclone(*args: str) -> str:
    result = subprocess.run(["rclone", *args], check=False, capture_output=True, text=True)
    if result.returncode:
        raise rclone_failed(args[0], result)
    return result.stdout


def listing(path: str) -> list[str] | None:
    """The names in a remote folder, or None if there is no such folder."""
    result = subprocess.run(["rclone", "lsf", path], check=False, capture_output=True, text=True)
    if result.returncode == 3:  # rclone: directory not found
        return None
    if result.returncode:
        raise rclone_failed("lsf", result)
    return result.stdout.split()


def read_latest(remote: str) -> dict[str, str]:
    if LATEST not in (listing(remote) or []):
        return {}
    latest: dict[str, str] = json.loads(rclone("cat", f"{remote}/{LATEST}"))
    return latest


def cached(directory: Path) -> list[Path]:
    """The files of a harvest cache, leaving out hidden ones such as .DS_Store."""
    return sorted(p for p in directory.rglob("*")
                  if p.is_file() and not any(part.startswith(".") for part in p.relative_to(directory).parts))


def contents_of(files: list[Path], root: Path) -> str:
    return "".join(f"{sha256(p)}  {p.relative_to(root).as_posix()}\n" for p in files)


def cache_hash(source: str, directory: Path) -> str | None:
    """The SHA-256 of the CONTENTS a harvest cache has as a snapshot, wherever it lies; None if it is empty."""
    lines = [f"{sha256(p)}  {CACHES[source]}/{p.relative_to(directory).as_posix()}\n" for p in cached(directory)]
    return hashlib.sha256("".join(lines).encode()).hexdigest() if lines else None


def known_snapshots(root: Path) -> dict[str, str]:
    path = root / KNOWN
    known: dict[str, str] = json.loads(path.read_text()) if path.is_file() else {}
    return known


def note_snapshot(root: Path, folder: str, contents: str) -> None:
    """Remember the folder that holds this content, beside those noted before."""
    known = known_snapshots(root) | {hashlib.sha256(contents.encode()).hexdigest(): folder}
    (root / KNOWN).write_text(json.dumps(known, indent=2) + "\n")


def record_path(built: Path) -> Path:
    """The build record of a file, beside it: its own SHA-256 and what it was built from."""
    return built.with_name(built.name + ".built_from.json")


def write_record(built: Path, **built_from: str) -> None:
    record_path(built).write_text(json.dumps({"sha256": sha256(built), **built_from}, indent=2) + "\n")


@contextmanager
def built_from_cache(source: str, directory: Path, out: Path, whole: bool = True,
                     tables: str | None = None) -> Iterator[None]:
    """
    Around reading a harvest cache and writing the file built from it: records the cache in the file's build record,
    and the version of the AAT tables (tables_provenance) if the build reads them.

    There is no record if the file is not built from the whole cache and nothing else (whole=False), or if the
    cache changed meanwhile.
    """
    record_path(out).unlink(missing_ok=True)
    before = cache_hash(source, directory) if whole else None
    yield
    if before is None:
        print(f"⚠️  No build record for {out}: not built from a whole harvest cache alone")
    elif cache_hash(source, directory) != before:
        print(f"⚠️  No build record for {out}: {directory} changed during the build")
    else:
        write_record(out, cache_sha256=before, **({"tables": tables} if tables else {}))


def read_record(built: Path) -> dict[str, str]:
    """A file's build record; empty if there is none, or if it describes another version of the file."""
    path = record_path(built)
    record: dict[str, str] = json.loads(path.read_text()) if built.is_file() and path.is_file() else {}
    return record if record and record["sha256"] == sha256(built) else {}


def built_from(spec: GraphSpec, root: Path) -> dict[str, str | None]:
    """
    What a graph's file was built from, for the load log: the harvest snapshot, the SHA-256 of its CONTENTS, and
    the AAT tables. Follows the build records from the file to its staging file to the cache.

    A value is None if a record is missing or a file is not the one recorded. The snapshot is also None if no
    folder pushed or pulled here has that hash.
    """
    record = read_record(root / spec.file)
    tables = record.get("tables")
    if "staging_sha256" in record:
        staging = [read_record(root / s.file) for s in load_manifest().values()
                   if s.layer == "staging" and s.source == spec.source]
        record = next((r for r in staging if r.get("sha256") == record["staging_sha256"]), {})
    cache = record.get("cache_sha256")
    return {"snapshot": known_snapshots(root).get(cache) if cache else None, "cache_sha256": cache, "tables": tables}


def age(folder: str) -> tuple[str, int]:
    """Orders folders of one kind: date, then suffix. A build's name ends in a commit, so only its date counts."""
    name = folder.rsplit("/", 1)[-1]
    suffix = re.fullmatch(r"\d{4}-\d\d-\d\d-(\d+)", name) if folder.startswith("snapshots/") else None
    return name[:10], int(suffix[1]) if suffix else 1


def holds(remote: str, folder: str, contents: str) -> bool:
    """Whether a folder on the remote is a complete upload of exactly this content."""
    return CONTENTS in (listing(f"{remote}/{folder}") or []) and rclone("cat", f"{remote}/{folder}/{CONTENTS}") == contents


def check_secrets(files: list[Path]) -> None:
    secrets = [v.encode() for k, v in os.environ.items() if SECRET_NAME.search(k) and len(v) >= 8]
    bad = []
    for path in files:
        data = path.read_bytes()
        if KEY_IN_FILE.search(data) or any(s in data for s in secrets):
            bad.append(str(path))
    if bad:
        raise SystemExit(f"Nothing uploaded: {len(bad)} file(s) hold an API key or secret, e.g. {bad[:3]}")


def gather(root: Path) -> dict[str, tuple[str, list[Path]]]:
    """What there is to push: LATEST.json key -> (folder on the remote, files)."""
    found = {}
    for source, directory in CACHES.items():
        files = cached(root / directory)
        if files:
            day = date.fromtimestamp(max(p.stat().st_mtime for p in files)).isoformat()
            found[source] = (f"snapshots/{source}/{day}", files)
    dated = [root / spec.file for spec in load_manifest().values() if (root / spec.file).is_file()]
    built = dated + [p for p in [*map(record_path, dated), root / LOAD_LOG] if p.is_file()]
    if dated:
        day = date.fromtimestamp(max(p.stat().st_mtime for p in dated)).isoformat()
        git = subprocess.run(["git", "-C", str(root), "describe", "--always", "--dirty"],
                             check=False, capture_output=True, text=True)
        commit = git.stdout.strip() or "unknown"
        found["build"] = (f"builds/{day}-{commit}", built)
    return found


def upload(remote: str, folder: str, root: Path, files: list[Path], contents: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        with tarfile.open(work / ARCHIVE, "w:gz") as tar:
            for p in files:
                tar.add(p, arcname=p.relative_to(root).as_posix())
        (work / SUMS).write_text(f"{sha256(work / ARCHIVE)}  {ARCHIVE}\n")
        (work / CONTENTS).write_text(contents)
        for name in (ARCHIVE, SUMS, CONTENTS):  # CONTENTS last: it marks a complete upload
            rclone("copyto", "--immutable", str(work / name), f"{remote}/{folder}/{name}")


def push(remote: str, root: Path) -> None:
    found = gather(root)
    if not found:
        raise SystemExit(f"Nothing to push under {root}")
    check_secrets([p for _, files in found.values() for p in files])
    latest = read_latest(remote)
    for key, (folder, files) in found.items():
        contents = contents_of(files, root)
        newest = latest.get(key)
        if newest and holds(remote, newest, contents):
            print(f"{key}: already at {newest}")
            if key in CACHES:
                note_snapshot(root, newest, contents)
            continue
        target, n, uploaded = folder, 1, False
        while listing(f"{remote}/{target}") is not None:
            if holds(remote, target, contents):
                print(f"{key}: already at {target}")
                break
            n += 1
            target = f"{folder}-{n}"
        else:
            upload(remote, target, root, files, contents)
            uploaded = True
            print(f"{key}: {len(files)} file(s) to {target}")
        if key in CACHES:
            note_snapshot(root, target, contents)
        # Content that was already there is not news: it moves LATEST only to a later date or suffix
        if newest and (age(target) < age(newest) or (not uploaded and age(target) == age(newest))):
            print(f"{key}: LATEST stays at {newest}, not {target}")
        else:
            latest[key] = target
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / LATEST).write_text(json.dumps(latest, indent=2) + "\n")
        rclone("copyto", str(Path(tmp) / LATEST), f"{remote}/{LATEST}")


def fetch(remote: str, folder: str, work: Path) -> Path:
    """Download one folder, check it, and unpack it under work."""
    for name in (ARCHIVE, SUMS):
        rclone("copyto", f"{remote}/{folder}/{name}", str(work / name))
    if sha256(work / ARCHIVE) != (work / SUMS).read_text().split()[0]:
        raise SystemExit(f"{folder}: the archive does not match its SHA-256")
    with tarfile.open(work / ARCHIVE) as tar:
        tar.extractall(work / "out", filter="data")
    return work / "out"


def extra_files(folder: str, out: Path, root: Path) -> list[Path]:
    """Local files in a harvest cache that its snapshot lacks. A build shares its folders, so has none."""
    kind, _, rest = folder.partition("/")
    if kind != "snapshots":
        return []
    directory = CACHES[rest.split("/")[0]]
    return [p for p in cached(root / directory) if not (out / p.relative_to(root)).is_file()]


def pull(remote: str, root: Path, snapshot: str | None = None, force: bool = False) -> None:
    folders = [snapshot.strip("/")] if snapshot else list(read_latest(remote).values())
    if not folders:
        raise SystemExit(f"No {LATEST} at {remote}: push first, or name a --snapshot")
    with tempfile.TemporaryDirectory() as tmp:
        fetched, problems, extras = [], [], []
        for i, folder in enumerate(folders):
            work = Path(tmp) / str(i)
            work.mkdir()
            out = fetch(remote, folder, work)
            files = [p for p in out.rglob("*") if p.is_file()]
            if (root / LOAD_LOG).exists():  # this machine's own record: never compared, never overwritten
                files = [p for p in files if p.relative_to(out).as_posix() != LOAD_LOG]
            differ = [str(p.relative_to(out)) for p in files
                      if (there := root / p.relative_to(out)).is_file() and sha256(there) != sha256(p)]
            extra = extra_files(folder, out, root)
            if differ:
                problems.append(f"{folder}: {len(differ)} local file(s) differ, e.g. {differ[:3]}")
            if extra:
                names = [str(p.relative_to(root)) for p in extra[:3]]
                problems.append(f"{folder}: {len(extra)} local file(s) are not in it, e.g. {names}")
            fetched.append((folder, out, files))
            extras += extra
        if problems and not force:
            raise SystemExit("Nothing written.\n" + "\n".join(problems)
                             + "\nUse FORCE=1 to overwrite the files that differ and remove the others.")
        for folder, out, files in fetched:
            for p in files:
                there = root / p.relative_to(out)
                there.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(p, there)
            print(f"{folder}: {len(files)} file(s)")
        for p in extras:
            p.unlink()
        for folder, _, _ in fetched:
            kind, _, rest = folder.partition("/")
            if kind == "snapshots":
                source = rest.split("/")[0]
                note_snapshot(root, folder, contents_of(cached(root / CACHES[source]), root))
        if extras:
            print(f"removed {len(extras)} file(s) that were not in the snapshot")


def main() -> int:
    parser = argparse.ArgumentParser(description="Push or pull shared harvest caches and built graphs")
    parser.add_argument("command", choices=("push", "pull"))
    parser.add_argument("--remote", required=True, help="rclone remote and folder, or a local directory")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--snapshot", help="one folder to pull, e.g. snapshots/met/2026-12-29")
    parser.add_argument("--force", action="store_true", help="overwrite local files that differ")
    args = parser.parse_args()
    load_dotenv(args.root / ".env")
    remote = args.remote.rstrip("/")
    name = remote.split(":")[0] + ":"
    if ":" in remote and name not in rclone("listremotes").split():
        raise SystemExit(f"rclone has no remote {name} (set it up with: rclone config)")
    if args.command == "push":
        push(remote, args.root)
    else:
        pull(remote, args.root, args.snapshot, args.force)
    return 0


if __name__ == "__main__":
    sys.exit(main())
