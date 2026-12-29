"""Shared snapshots (process/harvest-snapshots), with a local directory standing in for the remote."""

import json
import shutil

import pytest

from paa_graph_kb import snapshots

pytestmark = pytest.mark.skipif(not shutil.which("rclone"), reason="rclone not installed")


def put(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def latest(remote):
    return json.loads((remote / "LATEST.json").read_text())


def test_round_trip(tmp_path):
    here, there, remote = tmp_path / "here", tmp_path / "there", tmp_path / "remote"
    put(here, "data/met/objects/1.json", '{"id": 1}')
    put(here, "data/staging/met_staging.ttl", "# met\n")
    snapshots.push(str(remote), here)
    snapshots.pull(str(remote), there)
    assert (there / "data/met/objects/1.json").read_text() == '{"id": 1}'
    assert (there / "data/staging/met_staging.ttl").read_text() == "# met\n"


def test_never_overwrites_a_snapshot(tmp_path):
    here, remote = tmp_path / "here", tmp_path / "remote"
    cached = put(here, "data/met/objects/1.json", "{}")
    snapshots.push(str(remote), here)
    first = latest(remote)["met"]
    snapshots.push(str(remote), here)
    assert latest(remote)["met"] == first
    cached.write_text('{"changed": true}')
    snapshots.push(str(remote), here)
    assert latest(remote)["met"] == first + "-2"
    snapshots.pull(str(remote), tmp_path / "old", snapshot=first)
    assert (tmp_path / "old/data/met/objects/1.json").read_text() == "{}"


def test_pull_keeps_local_changes_unless_forced(tmp_path):
    here, remote = tmp_path / "here", tmp_path / "remote"
    cached = put(here, "data/met/objects/1.json", "{}")
    snapshots.push(str(remote), here)
    cached.write_text("local")
    with pytest.raises(SystemExit, match="differ"):
        snapshots.pull(str(remote), here)
    assert cached.read_text() == "local"
    snapshots.pull(str(remote), here, force=True)
    assert cached.read_text() == "{}"


@pytest.mark.parametrize("text", ['{"next": "https://x?apikey=0123456789ab"}', '{"note": "s3cret-value-123"}'])
def test_refuses_secrets(tmp_path, monkeypatch, text):
    monkeypatch.setenv("SOME_APIKEY", "s3cret-value-123")
    put(tmp_path / "here", "data/ham/objects/1.json", text)
    with pytest.raises(SystemExit, match="secret"):
        snapshots.push(str(tmp_path / "remote"), tmp_path / "here")
    assert not (tmp_path / "remote").exists()
