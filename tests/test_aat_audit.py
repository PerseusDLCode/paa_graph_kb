from pathlib import Path
from typing import Any

from paa_graph_kb.utils.aat_check import AAT, fetch_labels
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


class FakeSession:
    """Answers the label query with one concept and the presence query with another."""

    def post(self, url: str, data: dict[str, str], **kwargs: Any) -> Any:
        query = data["query"]
        rows = ([{"s": {"value": AAT + "300000001"}, "label": {"value": "Hellenic"}}]
                if "300404670" in query else [{"s": {"value": AAT + "300000002"}}])

        class Response:
            def raise_for_status(self) -> None: ...
            def json(self) -> Any:
                return {"results": {"bindings": rows}}

        return Response()


def test_fetch_labels_statuses() -> None:
    labels = fetch_labels(["300000001", "300000002", "300000003"], FakeSession())  # type: ignore[arg-type]
    assert [labels[i].status for i in sorted(labels)] == ["ok", "no-english-label", "absent"]
    assert labels["300000001"].label == "Hellenic"
