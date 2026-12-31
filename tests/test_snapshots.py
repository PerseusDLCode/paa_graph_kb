"""Shared snapshots (process/harvest-snapshots), with a local directory standing in for the remote."""

import json
import os
import shutil

import pytest

from paa_graph_kb import snapshots
from paa_graph_kb.graphdb.manifest import load_manifest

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


def test_pull_makes_a_cache_match_the_snapshot_only_if_forced(tmp_path):
    here, remote = tmp_path / "here", tmp_path / "remote"
    put(here, "data/ham/objects/1.json", "{}")
    put(here, "data/staging/ham_staging.ttl", "# ham\n")
    snapshots.push(str(remote), here)
    extra = put(here, "data/ham/objects/2.json", "{}")
    other = put(here, "data/staging/mine.ttl", "# not in the build\n")
    hidden = put(here, "data/ham/objects/.DS_Store", "x")
    with pytest.raises(SystemExit, match="2.json"):
        snapshots.pull(str(remote), here)
    assert extra.exists()
    snapshots.pull(str(remote), here, force=True)
    assert not extra.exists()
    assert other.exists() and hidden.exists()


def test_an_older_cache_does_not_become_latest(tmp_path, capsys):
    remote = tmp_path / "remote"
    newer = put(tmp_path / "new", "data/met/objects/1.json", '{"v": 2}')
    older = put(tmp_path / "old", "data/met/objects/1.json", '{"v": 1}')
    os.utime(newer, (1_800_000_000, 1_800_000_000))
    os.utime(older, (1_700_000_000, 1_700_000_000))
    snapshots.push(str(remote), tmp_path / "new")
    first = latest(remote)["met"]
    snapshots.push(str(remote), tmp_path / "old")
    assert latest(remote)["met"] == first
    assert len(list((remote / "snapshots/met").iterdir())) == 2
    assert f"LATEST stays at {first}" in capsys.readouterr().out


def test_a_refused_pull_writes_nothing(tmp_path):
    here, there, remote = tmp_path / "here", tmp_path / "there", tmp_path / "remote"
    put(here, "data/ham/objects/1.json", "{}")
    put(here, "data/staging/ham_staging.ttl", "# ham\n")
    snapshots.push(str(remote), here)
    put(there, "data/staging/ham_staging.ttl", "# local\n")  # in the build, checked after the cache
    with pytest.raises(SystemExit, match="differ"):
        snapshots.pull(str(remote), there)
    assert not (there / "data/ham").exists()


@pytest.mark.parametrize("text", ['{"apikey": "0123456789ab"}', '{"next": "https://x?apikey%3D0123456789ab"}'])
def test_refuses_other_forms_of_key(tmp_path, text):
    put(tmp_path / "here", "data/ham/objects/1.json", text)
    with pytest.raises(SystemExit, match="secret"):
        snapshots.push(str(tmp_path / "remote"), tmp_path / "here")


def test_shows_what_rclone_said(tmp_path):
    with pytest.raises(SystemExit, match="rclone cat failed:(.|\n)*not found"):
        snapshots.rclone("cat", str(tmp_path / "nothing"))


def test_an_unchanged_build_is_not_uploaded_again(tmp_path):
    here, remote = tmp_path / "here", tmp_path / "remote"
    built = put(here, "data/staging/ham_staging.ttl", "# ham\n")
    os.utime(built, (1_700_000_000, 1_700_000_000))
    snapshots.push(str(remote), here)
    first = latest(remote)["build"]
    os.utime(built, (1_800_000_000, 1_800_000_000))  # rebuilt later, with the same content
    snapshots.push(str(remote), here)
    assert latest(remote)["build"] == first
    assert len(list((remote / "builds").iterdir())) == 1


@pytest.mark.parametrize("force", [False, True])
def test_pull_leaves_the_local_load_log_alone(tmp_path, force):
    here, there, remote = tmp_path / "here", tmp_path / "there", tmp_path / "remote"
    put(here, "data/staging/ham_staging.ttl", "# ham\n")
    put(here, snapshots.LOAD_LOG, "theirs\n")
    snapshots.push(str(remote), here)
    mine = put(there, snapshots.LOAD_LOG, "mine\n")
    snapshots.pull(str(remote), there, force=force)
    assert mine.read_text() == "mine\n"
    assert (there / "data/staging/ham_staging.ttl").exists()
    snapshots.pull(str(remote), tmp_path / "fresh")
    assert (tmp_path / "fresh" / snapshots.LOAD_LOG).read_text() == "theirs\n"


def test_an_old_build_does_not_become_latest(tmp_path):
    remote = tmp_path / "remote"
    newer = put(tmp_path / "new", "data/staging/ham_staging.ttl", "# new\n")
    older = put(tmp_path / "old", "data/staging/ham_staging.ttl", "# old\n")
    log = put(tmp_path / "old", snapshots.LOAD_LOG, "loaded yesterday\n")
    os.utime(newer, (1_750_000_000, 1_750_000_000))
    os.utime(older, (1_700_000_000, 1_700_000_000))
    os.utime(log, (1_800_000_000, 1_800_000_000))  # a late load does not make the build newer
    snapshots.push(str(remote), tmp_path / "new")
    first = latest(remote)["build"]
    snapshots.push(str(remote), tmp_path / "old")
    assert latest(remote)["build"] == first
    assert len(list((remote / "builds").iterdir())) == 2


def test_pushing_an_earlier_build_of_the_same_day_again_keeps_latest(tmp_path):
    here, remote = tmp_path / "here", tmp_path / "remote"
    built = put(here, "data/staging/ham_staging.ttl", "# one\n")
    snapshots.push(str(remote), here)
    built.write_text("# two\n")
    snapshots.push(str(remote), here)
    second = latest(remote)["build"]
    built.write_text("# one\n")
    snapshots.push(str(remote), here)
    assert latest(remote)["build"] == second


def built_from_met(root, linkedart=1_750_000_000, staging=1_750_000_000):
    """A Met cache of 1_700_000_000 and the files built from it."""
    cache = put(root, "data/met/objects/1.json", "{}")
    os.utime(cache, (1_700_000_000, 1_700_000_000))
    for name, when in (("linkedart", linkedart), ("staging", staging)):
        os.utime(put(root, f"data/{name}/met_{name}.ttl", "# met\n"), (when, when))
    return cache


def test_a_load_names_the_snapshot_after_a_push_or_a_pull(tmp_path):
    here, there, remote = tmp_path / "here", tmp_path / "there", tmp_path / "remote"
    built_from_met(here)
    spec = load_manifest()["met-linkedart"]
    before, digest = snapshots.cache_used(spec, here)
    assert before is None and digest
    snapshots.push(str(remote), here)
    folder = latest(remote)["met"]
    assert digest == snapshots.sha256(remote / folder / "CONTENTS")
    assert snapshots.cache_used(spec, here) == (folder, digest)
    (here / snapshots.RECORD).unlink()
    snapshots.push(str(remote), here)  # nothing new to upload, noted all the same
    assert snapshots.cache_used(spec, here) == (folder, digest)
    snapshots.pull(str(remote), there)
    assert snapshots.cache_used(spec, there) == (folder, digest)


def test_a_changed_cache_is_not_the_snapshot(tmp_path):
    cache = built_from_met(tmp_path / "here")
    snapshots.push(str(tmp_path / "remote"), tmp_path / "here")
    spec = load_manifest()["met-staging"]
    _, digest = snapshots.cache_used(spec, tmp_path / "here")
    cache.write_text('{"changed": true}')
    os.utime(cache, (1_700_000_000, 1_700_000_000))
    folder, changed = snapshots.cache_used(spec, tmp_path / "here")
    assert folder is None and changed not in (None, digest)


@pytest.mark.parametrize("old", ["linkedart", "staging"])
def test_a_file_older_than_the_cache_was_not_built_from_it(tmp_path, old):
    built_from_met(tmp_path, **{old: 1_600_000_000})
    assert snapshots.cache_used(load_manifest()["met-linkedart"], tmp_path) == (None, None)


def test_a_source_without_a_harvest_cache_has_no_snapshot(tmp_path):
    assert snapshots.cache_used(load_manifest()["perseus-staging"], tmp_path) == (None, None)
