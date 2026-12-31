"""Shared snapshots (process/harvest-snapshots), with a local directory standing in for the remote."""

import json
import os
import shutil

import pytest

from paa_graph_kb import run_constructs, snapshots
from paa_graph_kb.graphdb.manifest import load_manifest
from paa_graph_kb.harvesters import cleveland_harvester
from paa_graph_kb.utils import bundle_jsonld, met_staging_from_cache
from paa_graph_kb.vocabularies.aat_tables import tables_provenance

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


NOTHING = {"snapshot": None, "cache_sha256": None, "tables": None}
MET = load_manifest()["met-linkedart"]


def harvest(root, title, when=1_700_000_000, cache="data/met/objects"):
    """A Met cache of one object; pulls and copies keep such old times."""
    path = put(root, f"{cache}/1.json", json.dumps({"objectID": 1, "title": title}))
    os.utime(path, (when, when))
    return path.parent


def stage(root, monkeypatch, cache="data/met/objects"):
    monkeypatch.setattr("sys.argv", ["x", "--cache-dir", str(root / cache),
                                     "--out", str(root / "data/staging/met_staging.ttl")])
    met_staging_from_cache.main()


def linkedart(root):
    templates = put(root, "templates/t.rq", "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }").parent
    out = root / "data/linkedart/met_linkedart.ttl"
    out.parent.mkdir(parents=True, exist_ok=True)
    run_constructs.run(root / "data/staging/met_staging.ttl", templates, out)


def build(root, monkeypatch, cache="data/met/objects"):
    stage(root, monkeypatch, cache)
    linkedart(root)


def test_a_build_from_an_old_cache_does_not_name_the_harvest_pulled_after_it(tmp_path, monkeypatch):
    cliff, giulia, remote = tmp_path / "cliff", tmp_path / "giulia", str(tmp_path / "remote")
    old = snapshots.cache_hash("met", harvest(cliff, "old"))
    build(cliff, monkeypatch)
    harvest(giulia, "new")  # harvested before that build, pushed after it
    snapshots.push(remote, giulia)
    snapshots.pull(remote, cliff, force=True)
    assert snapshots.cache_hash("met", cliff / "data/met/objects") != old
    log = snapshots.built_from(MET, cliff)
    assert (log["snapshot"], log["cache_sha256"]) == (None, old)


def test_a_build_from_a_new_cache_does_not_name_the_older_harvest_pulled_after_it(tmp_path, monkeypatch):
    here, other, remote = tmp_path / "here", tmp_path / "other", str(tmp_path / "remote")
    harvest(other, "old", when=1_600_000_000)
    snapshots.push(remote, other)
    older = latest(tmp_path / "remote")["met"]
    harvest(here, "new")
    build(here, monkeypatch)
    snapshots.push(remote, here)
    newer = latest(tmp_path / "remote")["met"]
    snapshots.pull(remote, here, snapshot=older, force=True)
    assert newer != older
    assert set(snapshots.known_snapshots(here).values()) == {older, newer}
    assert snapshots.built_from(MET, here)["snapshot"] == newer


def test_a_pull_onto_an_empty_machine_names_the_snapshot(tmp_path, monkeypatch):
    here, there, remote = tmp_path / "here", tmp_path / "there", tmp_path / "remote"
    harvest(here, "x")
    build(here, monkeypatch)
    snapshots.push(str(remote), here)
    snapshots.pull(str(remote), there)
    folder = latest(remote)["met"]
    log = snapshots.built_from(MET, there)
    assert log == snapshots.built_from(MET, here)
    assert log["snapshot"] == folder
    assert log["cache_sha256"] == snapshots.sha256(remote / folder / "CONTENTS")
    assert log["tables"] == tables_provenance()
    assert snapshots.built_from(load_manifest()["met-staging"], there) == log
    (here / snapshots.KNOWN).unlink()
    snapshots.push(str(remote), here)  # nothing new to upload, noted all the same
    assert snapshots.built_from(MET, here) == log


def test_staging_rebuilt_without_its_linked_art_gives_null(tmp_path, monkeypatch):
    harvest(tmp_path, "old")
    build(tmp_path, monkeypatch)
    harvest(tmp_path, "new")
    stage(tmp_path, monkeypatch)
    log = snapshots.built_from(MET, tmp_path)
    assert (log["snapshot"], log["cache_sha256"]) == (None, None)
    assert snapshots.built_from(load_manifest()["met-staging"], tmp_path)["cache_sha256"]


def test_a_cache_outside_the_default_folder_is_the_one_recorded(tmp_path, monkeypatch):
    harvest(tmp_path, "default")
    harvest(tmp_path, "elsewhere", cache="new_harvest")
    build(tmp_path, monkeypatch, cache="new_harvest")
    harvest(tmp_path, "elsewhere")  # moved to the default folder once checked, and pushed
    snapshots.push(str(tmp_path / "remote"), tmp_path)
    assert snapshots.built_from(MET, tmp_path)["snapshot"] == latest(tmp_path / "remote")["met"]


@pytest.mark.parametrize("change", ["edited", "no record", "no file"])
def test_a_file_that_is_not_the_one_recorded_gives_null(tmp_path, monkeypatch, change):
    harvest(tmp_path, "x")
    build(tmp_path, monkeypatch)
    built = tmp_path / MET.file
    if change == "edited":
        built.write_text("# edited\n")
    else:
        (snapshots.record_path(built) if change == "no record" else built).unlink()
    assert snapshots.built_from(MET, tmp_path) == NOTHING


def test_a_build_without_records_is_pulled_and_gives_null(tmp_path):
    here, there, remote = tmp_path / "here", tmp_path / "there", tmp_path / "remote"
    harvest(here, "x")
    put(here, str(MET.file), "# built before there were records\n")
    snapshots.push(str(remote), here)
    snapshots.pull(str(remote), there)
    assert snapshots.built_from(MET, there) == NOTHING


@pytest.mark.parametrize("case", ["changed", "not whole", "empty"])
def test_no_record_and_no_old_one_left(tmp_path, capsys, case):
    cache = harvest(tmp_path, "x")
    out = put(tmp_path, "out.ttl", "# same\n")
    with snapshots.built_from_cache("met", cache, out):
        pass
    assert snapshots.read_record(out)
    if case == "empty":
        (cache / "1.json").unlink()
    with snapshots.built_from_cache("met", cache, out, whole=case != "not whole"):
        if case == "changed":
            harvest(tmp_path, "y")
    assert not snapshots.record_path(out).exists()
    assert "No build record" in capsys.readouterr().out


def test_a_record_does_not_date_the_build(tmp_path):
    built = put(tmp_path, str(MET.file), "# met\n")
    os.utime(built, (1_700_000_000, 1_700_000_000))
    snapshots.write_record(built, tables="x")
    folder, files = snapshots.gather(tmp_path)["build"]
    assert folder.startswith("builds/2023-11-14-")
    assert files == [built, snapshots.record_path(built)]


def test_perseus_has_tables_but_no_harvest(tmp_path):
    spec = load_manifest()["perseus-images-linkedart"]
    staging = put(tmp_path, "data/staging/perseus_images.ttl", "# images\n")
    snapshots.write_record(put(tmp_path, str(spec.file), "# built\n"),
                           staging_sha256=snapshots.sha256(staging), tables="v1")
    assert snapshots.built_from(spec, tmp_path) == {**NOTHING, "tables": "v1"}


def test_a_staging_record_without_tables_stays_valid(tmp_path):
    out = put(tmp_path, str(load_manifest()["met-staging"].file), "# staged\n")
    with snapshots.built_from_cache("met", harvest(tmp_path, "x"), out):
        pass
    log = snapshots.built_from(load_manifest()["met-staging"], tmp_path)
    assert log["cache_sha256"] and log["tables"] is None


def test_a_getty_bundle_records_its_cache(tmp_path, monkeypatch):
    cache = put(tmp_path, "getty/1.json", "{}").parent
    out = tmp_path / "bundle.json"
    monkeypatch.setattr("sys.argv", ["x", "--input-dir", str(cache), "--output", str(out)])
    bundle_jsonld.main()
    assert snapshots.read_record(out)["cache_sha256"] == snapshots.cache_hash("getty", cache)


def test_cleveland_records_the_cache_its_own_harvest_filled(tmp_path, monkeypatch):
    class Answer:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"info": {"total": 1}, "data": [{"id": 1, "accession_number": "1926.549"}]}

    cache, out = tmp_path / "cache", tmp_path / "cleveland.ttl"
    monkeypatch.setenv("CLEVELAND_OBJ_DIR", str(cache))
    monkeypatch.setattr("requests.Session.get", lambda *a, **k: Answer())
    monkeypatch.setattr("sys.argv", ["x", "--out", str(out)])
    cleveland_harvester.main()
    assert snapshots.read_record(out)["cache_sha256"] == snapshots.cache_hash("cleveland", cache)
    monkeypatch.setattr("sys.argv", ["x", "--out", str(out), "--no-cache"])
    cleveland_harvester.main()
    assert not snapshots.record_path(out).exists()
