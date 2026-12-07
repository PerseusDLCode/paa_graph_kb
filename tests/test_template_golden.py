"""Golden-file check for the CONSTRUCT templates (track-a/template-audit).

Each template is run over the small staging fixture of each source in
tests/fixtures/templates/ and compared with the stored output. A change in
template output fails here; if the change is intended, regenerate with
tests/fixtures/templates/generate.py and review the diff.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from rdflib import Graph
from rdflib.compare import isomorphic

ROOT = Path(__file__).parent.parent
FIXTURES = Path(__file__).parent / "fixtures/templates"
TEMPLATES = sorted((ROOT / "src/paa_graph_kb/resources/templates").glob("*.rq"))
SOURCES = ["ham", "met", "perseus"]


@pytest.fixture(scope="module", params=SOURCES)
def staging(request: pytest.FixtureRequest) -> tuple[str, Graph]:
    g = Graph()
    g.parse(FIXTURES / request.param / "staging.ttl", format="turtle")
    return request.param, g


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda p: p.stem)
def test_template_matches_golden(staging: tuple[str, Graph], template: Path) -> None:
    source, g = staging
    actual = g.query(template.read_text()).graph
    golden_path = FIXTURES / source / "golden" / f"{template.stem}.ttl"
    expected = Graph()
    if golden_path.exists():
        expected.parse(golden_path, format="turtle")
    assert isomorphic(actual, expected)
