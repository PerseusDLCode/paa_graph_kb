"""BIND placement in the CONSTRUCT templates (track-a/template-restructure, phase 1).

A BIND inside an OPTIONAL cannot see variables bound outside it in engines that follow
SPARQL 1.1 (rdflib), so the node was silently dropped. These cases cover what the golden
fixtures do not: birth and death data (absent from staging today), and missing inputs.
"""
from __future__ import annotations

from pathlib import Path

from rdflib import Graph

TEMPLATES = Path(__file__).parent.parent / "src/paa_graph_kb/resources/templates"
PREFIX = "@prefix stg: <https://aa.perseus.org/staging#> .\n"


def construct(template: str, staging: str) -> Graph:
    g = Graph().parse(data=PREFIX + staging, format="turtle")
    return g.query((TEMPLATES / template).read_text()).graph


def subjects_with(g: Graph, segment: str) -> set[str]:
    return {str(s) for s in g.subjects() if f"/{segment}/" in str(s)}


def test_person_birth_death_and_places_are_built() -> None:
    g = construct("16_construct_persons.rq", """
        <urn:p1> a stg:Person ; stg:personid 7 ; stg:personDisplayName "Ann" ;
            stg:personBirthYear "-500" ; stg:personBirthPlace "Athens" ; stg:personDeathYear "-430" .
    """)
    assert len(subjects_with(g, "event")) == 2
    assert len(subjects_with(g, "timespan")) == 2
    assert len(subjects_with(g, "place")) == 1  # birth place only; no death place staged


def test_person_without_display_name_is_not_created() -> None:
    g = construct("16_construct_persons.rq", "<urn:p2> a stg:Person ; stg:personid 8 .")
    assert len(g) == 0


def test_description_note_only_for_staged_fields() -> None:
    g = construct("08_construct_descriptions.rq", """
        <urn:o> a stg:Object ; stg:source "ham" ; stg:objectid 1 ; stg:description "d" .
    """)
    assert len(subjects_with(g, "text")) == 1


def test_image_dimension_nodes_only_for_staged_fields() -> None:
    g = construct("15_construct_images.rq", """
        <urn:o> a stg:Object ; stg:source "ham" ; stg:objectid 1 ; stg:hasImage <urn:i> .
        <urn:i> stg:imageid 5 ; stg:imageWidth 100 .
    """)
    assert len(subjects_with(g, "dimension")) == 1  # width, not height


def test_publication_year_and_publisher_nodes_are_built() -> None:
    g = construct("18_construct_publications.rq", """
        <urn:b> a stg:Publication ; stg:publicationid 3 ; stg:publicationTitle "T" ;
            stg:publicationYear 1900 ; stg:publisher "Pub" .
    """)
    assert len(subjects_with(g, "timespan")) == 1
    assert len(subjects_with(g, "assignment")) == 1
