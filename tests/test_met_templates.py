"""Met-specific CONSTRUCT templates (26: persons, 27: person-production for artists without a constituentID)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS

from paa_graph_kb.harvesters.met_harvester import met_object_to_staging
from paa_graph_kb.models.met.models import MetObject

CRM = Namespace("http://www.cidoc-crm.org/cidoc-crm/")
LA = Namespace("https://linked.art/ns/terms/")
TEMPLATES = Path(__file__).parent.parent / "src/paa_graph_kb/resources/templates"
ULAN = "http://vocab.getty.edu/page/ulan/500028012"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def person_iri(key: str) -> URIRef:
    return URIRef(f"https://aa.perseus.org/id/person/{sha(key)}")


def construct(g: Graph, template: str) -> Graph:
    return g.query((TEMPLATES / template).read_text()).graph


def obj(object_id: int, **fields) -> MetObject:
    return MetObject.model_validate({"objectID": object_id, "title": f"Object {object_id}", **fields})


@pytest.fixture
def staging() -> Graph:
    g = Graph()
    for o in (
        # 1: a constituent with a Met ID (template 17's territory), plus the flat artist* block
        obj(1, constituents=[{"constituentID": 161, "role": "Artist", "name": "Amasis Painter",
                              "constituentULAN_URL": ULAN}],
            artistDisplayName="Amasis Painter", artistRole="Artist", artistAlphaSort="Amasis Painter",
            artistDisplayBio="Greek, active ca. 560-515 BCE", artistNationality="Greek"),
        # 2, 3: same artist, no constituent, same ULAN -> one person
        obj(2, artistDisplayName="Euphronios", artistRole="Artist", artistULAN_URL="http://vocab.getty.edu/page/ulan/1"),
        obj(3, artistDisplayName="Euphronios (painter)", artistRole="Artist",
            artistULAN_URL="http://vocab.getty.edu/page/ulan/1"),
        # 4, 5: same name, no ULAN, case differs -> one person
        obj(4, artistDisplayName="Unknown Painter", artistRole="Artist"),
        obj(5, artistDisplayName="unknown painter", artistRole="Attributed to"),
    ):
        met_object_to_staging(g, o)
    return g


def test_constituent_person_keeps_id_iri(staging):
    out = construct(staging, "26_construct_met_persons.rq")
    p = URIRef("https://aa.perseus.org/id/person/161")
    assert (p, RDF.type, CRM["E21_Person"]) in out
    assert (p, RDFS.label, Literal("Amasis Painter")) in out
    assert (p, OWL.sameAs, URIRef(ULAN)) in out
    assert any(out.objects(p, CRM.P3_has_note))  # display bio kept as a note


def test_same_ulan_collapses_to_one_person(staging):
    out = construct(staging, "26_construct_met_persons.rq")
    p = person_iri("ulan|http://vocab.getty.edu/page/ulan/1")
    assert (p, RDF.type, CRM["E21_Person"]) in out
    assert len(list(out.objects(p, OWL.sameAs))) == 1


def test_same_name_without_ulan_collapses_case_insensitively(staging):
    out = construct(staging, "26_construct_met_persons.rq")
    assert (person_iri("met|name|unknown painter"), RDF.type, CRM["E21_Person"]) in out
    # Amasis Painter (161), Euphronios (ULAN 1) and Unknown Painter (name hash): 3 persons for 5 objects
    assert len(set(out.subjects(RDF.type, CRM["E21_Person"]))) == 3


def test_production_links_for_artists_without_constituent_id(staging):
    out = construct(staging, "27_construct_met_person_production.rq")
    ulan_person = person_iri("ulan|http://vocab.getty.edu/page/ulan/1")
    prods = {s for s in out.subjects(CRM.P14_carried_out_by, ulan_person)}
    assert len(prods) == 2  # objects 2 and 3
    assert len(list(out.subjects(CRM["P02_has_range"], ulan_person))) == 2  # one role assignment each
    name_person = person_iri("met|name|unknown painter")
    assert len(list(out.subjects(CRM.P14_carried_out_by, name_person))) == 2  # objects 4 and 5


def test_constituents_with_ids_are_left_to_template_17(staging):
    out = construct(staging, "27_construct_met_person_production.rq")
    assert not list(out.subjects(CRM.P14_carried_out_by, URIRef("https://aa.perseus.org/id/person/161")))


def test_templates_ignore_other_sources():
    g = Graph()
    met_object_to_staging(g, obj(9, artistDisplayName="Someone", artistRole="Artist"), source="ham")
    assert len(construct(g, "26_construct_met_persons.rq")) == 0
    assert len(construct(g, "27_construct_met_person_production.rq")) == 0


def test_images_one_digital_object_per_image_url():
    g = Graph()
    shared = "https://images.metmuseum.org/CRDImages/gr/original/shared.jpg"
    met_object_to_staging(g, obj(
        1, primaryImage=shared, additionalImages=["https://images.metmuseum.org/CRDImages/gr/original/b.jpg"],
        rightsAndReproduction="Image copyright (c) The Met"))
    met_object_to_staging(g, obj(2, primaryImage=shared))  # same image on a second object
    out = construct(g, "28_construct_met_images.rq")
    digital = set(out.subjects(RDF.type, LA.DigitalObject))
    assert len(digital) == 2  # shared.jpg once, b.jpg once
    d = URIRef(f"https://aa.perseus.org/id/digital/{sha('met:img:' + shared)}")
    assert (d, LA.access_point, URIRef(shared)) in out
    assert (d, RDFS.label, Literal("shared.jpg")) in out
    assert len(list(out.subjects(LA.digitally_shown_by, d))) == 2  # both objects show it
    assert len(list(out.subjects(RDF.type, CRM.E30_Right))) == 1  # only object 1 has rights text


def test_images_url_with_spaces_gets_encoded_iri():
    g = Graph()
    met_object_to_staging(g, obj(3, primaryImage="https://images.metmuseum.org/CRDImages/gr/original/DP 1  74.jpg"))
    out = construct(g, "28_construct_met_images.rq")
    out.serialize(format="turtle")  # must not raise
    assert len(set(out.subjects(RDF.type, LA.DigitalObject))) == 1


def test_images_ignore_other_sources_and_imageless_objects():
    g = Graph()
    met_object_to_staging(g, obj(4, primaryImage="https://x.example/a.jpg"), source="ham")
    met_object_to_staging(g, obj(5))
    assert len(construct(g, "28_construct_met_images.rq")) == 0
