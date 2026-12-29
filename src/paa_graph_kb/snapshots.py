"""
Share harvest caches and built graphs through an rclone remote (process/harvest-snapshots).

    python -m paa_graph_kb.snapshots push --remote paabox:paa_data
    python -m paa_graph_kb.snapshots pull --remote paabox:paa_data [--snapshot PATH] [--force]

On the remote, each snapshot is a folder holding one archive, its SHA-256 and the list of what is in it:

    snapshots/<source>/<date of the newest cached file>/   a harvest cache
    builds/<date>-<git commit>/                            the files in graphs.toml and the load log
    LATEST.json                                            the newest of each

A folder is never overwritten: different content under the same name gets a suffix (-2, -3, ...).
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
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

from paa_graph_kb.graphdb.manifest import load_manifest

CACHES = {
    "ham": "data/ham/objects",
    "met": "data/met/objects",
    "cleveland": "data/cleveland/objects",
    "getty": "data/getty/objects",
}
LOAD_LOG = "data/graphdb_load_log.jsonl"
ARCHIVE, SUMS, CONTENTS, LATEST = "archive.tar.gz", "SHA256SUMS", "CONTENTS", "LATEST.json"
SECRET_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.IGNORECASE)
KEY_IN_URL = re.compile(rb"api_?key=[A-Za-z0-9-]{8,}", re.IGNORECASE)


def sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def rclone(*args: str) -> str:
    return subprocess.run(["rclone", *args], check=True, capture_output=True, text=True).stdout


def listing(path: str) -> list[str] | None:
    """The names in a remote folder, or None if there is no such folder."""
    result = subprocess.run(["rclone", "lsf", path], capture_output=True, text=True)
    if result.returncode == 3:  # rclone: directory not found
        return None
    result.check_returncode()
    return result.stdout.split()


def read_latest(remote: str) -> dict[str, str]:
    if LATEST not in (listing(remote) or []):
        return {}
    latest: dict[str, str] = json.loads(rclone("cat", f"{remote}/{LATEST}"))
    return latest


def check_secrets(files: list[Path]) -> None:
    secrets = [v.encode() for k, v in os.environ.items() if SECRET_NAME.search(k) and len(v) >= 8]
    bad = []
    for path in files:
        data = path.read_bytes()
        if KEY_IN_URL.search(data) or any(s in data for s in secrets):
            bad.append(str(path))
    if bad:
        raise SystemExit(f"Nothing uploaded: {len(bad)} file(s) hold an API key or secret, e.g. {bad[:3]}")


def gather(root: Path) -> dict[str, tuple[str, list[Path]]]:
    """What there is to push: LATEST.json key -> (folder on the remote, files)."""
    found = {}
    for source, directory in CACHES.items():
        files = sorted(p for p in (root / directory).rglob("*") if p.is_file())
        if files:
            day = date.fromtimestamp(max(p.stat().st_mtime for p in files)).isoformat()
            found[source] = (f"snapshots/{source}/{day}", files)
    names = [spec.file for spec in load_manifest().values()] + [Path(LOAD_LOG)]
    built = [root / name for name in names if (root / name).is_file()]
    if built:
        git = subprocess.run(["git", "-C", str(root), "describe", "--always", "--dirty"],
                             capture_output=True, text=True)
        commit = git.stdout.strip() or "unknown"
        found["build"] = (f"builds/{date.today().isoformat()}-{commit}", built)
    return found


def push(remote: str, root: Path) -> None:
    found = gather(root)
    if not found:
        raise SystemExit(f"Nothing to push under {root}")
    check_secrets([p for _, files in found.values() for p in files])
    latest = read_latest(remote)
    for key, (folder, files) in found.items():
        contents = "".join(f"{sha256(p)}  {p.relative_to(root).as_posix()}\n" for p in files)
        target, n = folder, 1
        while (names := listing(f"{remote}/{target}")) is not None:
            if CONTENTS in names and rclone("cat", f"{remote}/{target}/{CONTENTS}") == contents:
                print(f"{key}: already at {target}")
                break
            n += 1
            target = f"{folder}-{n}"
        else:
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                with tarfile.open(work / ARCHIVE, "w:gz") as tar:
                    for p in files:
                        tar.add(p, arcname=p.relative_to(root).as_posix())
                (work / SUMS).write_text(f"{sha256(work / ARCHIVE)}  {ARCHIVE}\n")
                (work / CONTENTS).write_text(contents)
                for name in (ARCHIVE, SUMS, CONTENTS):  # CONTENTS last: it marks a complete upload
                    rclone("copyto", "--immutable", str(work / name), f"{remote}/{target}/{name}")
            print(f"{key}: {len(files)} file(s) to {target}")
        latest[key] = target
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / LATEST).write_text(json.dumps(latest, indent=2) + "\n")
        rclone("copyto", str(Path(tmp) / LATEST), f"{remote}/{LATEST}")


def pull(remote: str, root: Path, snapshot: str | None = None, force: bool = False) -> None:
    folders = [snapshot] if snapshot else list(read_latest(remote).values())
    if not folders:
        raise SystemExit(f"No {LATEST} at {remote}: push first, or name a --snapshot")
    for folder in folders:
        with tempfile.TemporaryDirectory() as tmp:
            work, out = Path(tmp), Path(tmp) / "out"
            for name in (ARCHIVE, SUMS):
                rclone("copyto", f"{remote}/{folder}/{name}", str(work / name))
            if sha256(work / ARCHIVE) != (work / SUMS).read_text().split()[0]:
                raise SystemExit(f"{folder}: the archive does not match its SHA-256")
            with tarfile.open(work / ARCHIVE) as tar:
                tar.extractall(out, filter="data")
            files = [p for p in out.rglob("*") if p.is_file()]
            differ = [str(p.relative_to(out)) for p in files
                      if (there := root / p.relative_to(out)).is_file() and sha256(there) != sha256(p)]
            if differ and not force:
                raise SystemExit(f"{folder}: {len(differ)} local file(s) differ, e.g. {differ[:3]}; "
                                 "use FORCE=1 to overwrite them")
            for p in files:
                there = root / p.relative_to(out)
                there.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(p, there)
            print(f"{folder}: {len(files)} file(s)")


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
