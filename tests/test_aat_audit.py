from pathlib import Path

from paa_graph_kb.utils.aat_inventory import inventory


def test_inventory_pairs_ids_with_terms(tmp_path: Path) -> None:
    vocab = tmp_path / "src" / "paa_graph_kb" / "vocabularies" / "aat"
    vocab.mkdir(parents=True)
    (vocab / "cultures.csv").write_text(
        "source_term,scope,aat_id,aat_label,match,status,reviewer,date,note\n"
        "greek,all,300386130,Hellenic,exact,proposed,,,was 300000009\n"
        "unmapped,all,,,,proposed,,,\n", encoding="utf-8")
    templates = tmp_path / "src" / "templates"
    templates.mkdir()
    (templates / "t.rq").write_text(
        '  IF(CONTAINS(?r, "maker"), aat:300386167,\n  ("red-figure" aat:300020201)\n', encoding="utf-8")
    uses = {(u.aat_id, u.kind, u.term) for u in inventory(tmp_path)}
    assert uses == {
        ("300386130", "table:cultures", "greek"),
        ("300386167", "template-role:t.rq", "maker"),
        ("300020201", "template-table:t.rq", "red-figure"),
    }
