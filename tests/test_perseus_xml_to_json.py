"""Tests for the Perseus XML-to-JSON converter and its entity resolution."""

from pathlib import Path

import pytest

from paa_graph_kb.cli.perseus_xml_to_json import (
    attach_images,
    build_images,
    check_ids,
    read_artifacts,
    read_records,
)
from paa_graph_kb.utils.perseus_entities import UnknownEntityError, resolve_entities


# --- entities ---------------------------------------------------------------


def test_ccedil_is_c_cedilla():
    assert resolve_entities("Fran&ccedil;ois") == "François"


def test_xml_builtins_left_alone():
    text = "&lt;P&gt;a &amp; b &quot;c&quot; &apos;d&apos;&lt;/P&gt;"
    assert resolve_entities(text) == text


def test_perseus_extras():
    assert resolve_entities("&koppa;&longs;&epig-rough;") == "\u03d8\u03c3\u0370"


def test_longs_is_medial_sigma_not_final():
    assert resolve_entities("&longs;&longs;") == "\u03c3\u03c3"


def test_as_refs_writes_numeric_references():
    assert resolve_entities("Furtw&auml;ngler &lsqb;", as_refs=True) == "Furtw&#xE4;ngler &#x5B;"


def test_unknown_entity_names_entity_and_place():
    with pytest.raises(UnknownEntityError, match=r"&nosuch; in VaseArtifact.xml"):
        resolve_entities("a &nosuch; b", "VaseArtifact.xml")


# --- converter --------------------------------------------------------------

HEADER = '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE {root} SYSTEM "Artifact.dtd">\n'


def artifact(name: str, typ: str, extra: str = "") -> str:
    return f"<artifact><name>{name}</name><type>{typ}</type><summary></summary>{extra}</artifact>"


@pytest.fixture
def xml_dir(tmp_path: Path) -> Path:
    d = tmp_path / "original"
    d.mkdir()
    (d / "VaseArtifact.xml").write_text(
        HEADER.format(root="Vase")
        + "<Vase>"
        + artifact("Fran&ccedil;ois Vase", "Vase", "<essay_text>&lt;P&gt;Furtw&amp;auml;ngler&lt;/P&gt;</essay_text>")
        + artifact("Boston 01.8019", "Vase")
        + "</Vase>",
        encoding="utf-8",
    )
    (d / "BuildingArtifact.xml").write_text(
        HEADER.format(root="Building") + "<Building>" + artifact("Aegina, Altar", "Building") + "</Building>",
        encoding="utf-8",
    )
    (d / "ArtifactImg1987_1991.xml").write_text(
        HEADER.format(root="ArtifactImg")
        + "<ArtifactImg><img><archive_number>Perseus:image:1990.01.0001</archive_number>"
        + "<caption>Fran&ccedil;ois Vase, side A</caption><credits>Photo</credits></img></ArtifactImg>",
        encoding="utf-8",
    )
    (d / "ImageNames.xml").write_text(
        HEADER.format(root="ImageNames")
        + "<ImageNames><image><archive_number>Perseus:image:1990.01.0001</archive_number>"
        + "<name> Fran&ccedil;ois  Vase</name><secondary_name></secondary_name></image></ImageNames>",
        encoding="utf-8",
    )
    return d


def test_ids_follow_file_name_then_document_order(xml_dir: Path):
    objs = read_artifacts(xml_dir)
    assert [(o["id"], o["name"]) for o in objs] == [
        ("aa_1", "Aegina, Altar"),
        ("aa_2", "François Vase"),
        ("aa_3", "Boston 01.8019"),
    ]


def test_empty_fields_are_null_and_second_level_entities_resolved(xml_dir: Path):
    vase = read_artifacts(xml_dir)[1]
    assert vase["summary"] is None
    assert vase["essay_text"] == "<P>Furtwängler</P>"


def test_lossy_simulates_old_conversion(xml_dir: Path):
    vase = read_artifacts(xml_dir, lossy=True)[1]
    assert vase["name"] == "Franois Vase"


def test_unknown_entity_in_record_raises(xml_dir: Path):
    path = xml_dir / "GemArtifact.xml"
    path.write_text(HEADER.format(root="Gem") + "<Gem>" + artifact("Gem &nosuch;", "Gem") + "</Gem>")
    with pytest.raises(UnknownEntityError, match="&nosuch; in GemArtifact.xml"):
        read_records(path)


def test_check_ids_accepts_old_json_and_rejects_a_mismatch(xml_dir: Path):
    lossy = read_artifacts(xml_dir, lossy=True)
    old = [dict(r) for r in lossy]
    assert check_ids(lossy, old) == []
    old[1]["id"], old[2]["id"] = "aa_3", "aa_2"
    assert len(check_ids(lossy, old)) == 2


def test_images_and_object_image_join(xml_dir: Path):
    objs = read_artifacts(xml_dir)
    images, ids_by_name = build_images(xml_dir)
    assert images == [
        {
            "id": "1990.01.0001",
            "archive_number": "Perseus:image:1990.01.0001",
            "name": "François Vase",
            "caption": "François Vase, side A",
            "credits": "Photo",
        }
    ]
    attach_images(objs, images, ids_by_name)
    assert objs[1]["image"] == {
        "id": "1990.01.0001",
        "caption": "François Vase, side A",
        "credits": "Photo",
    }
    assert objs[0]["image"] is None
