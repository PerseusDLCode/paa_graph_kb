"""Met-specific CONSTRUCT templates (26: persons, 27: person-production for artists without a constituentID)."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SKOS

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
    assert (p, LA.equivalent, URIRef("http://vocab.getty.edu/ulan/500028012")) in out  # canonical, not the page URL
    assert any(out.objects(p, CRM.P3_has_note))  # display bio kept as a note


def test_same_ulan_collapses_to_one_person(staging):
    out = construct(staging, "26_construct_met_persons.rq")
    p = person_iri("ulan|http://vocab.getty.edu/ulan/1")
    assert (p, RDF.type, CRM["E21_Person"]) in out
    assert len(list(out.objects(p, LA.equivalent))) == 1


def test_same_name_without_ulan_collapses_case_insensitively(staging):
    out = construct(staging, "26_construct_met_persons.rq")
    assert (person_iri("met|name|unknown painter"), RDF.type, CRM["E21_Person"]) in out
    # Amasis Painter (161), Euphronios (ULAN 1) and Unknown Painter (name hash): 3 persons for 5 objects
    assert len(set(out.subjects(RDF.type, CRM["E21_Person"]))) == 3


def test_production_links_for_artists_without_constituent_id(staging):
    out = construct(staging, "27_construct_met_person_production.rq")
    ulan_person = person_iri("ulan|http://vocab.getty.edu/ulan/1")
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


def subject_tags(*terms_and_links) -> list[dict]:
    return [{"term": t, "AAT_URL": a, "Wikidata_URL": w} for t, a, w in terms_and_links]


@pytest.fixture
def subject_staging() -> Graph:
    g = Graph()
    horses = ("Horses", "http://vocab.getty.edu/page/aat/300250751", "https://www.wikidata.org/wiki/Q726")
    for o in (
        obj(1, tags=subject_tags(horses, ("Men", "http://vocab.getty.edu/page/aat/300025928", None))),
        obj(2, tags=subject_tags(("horses", "http://vocab.getty.edu/page/aat/300250751", None), ("Helmets", None, None))),
        obj(3),  # no tags
    ):
        met_object_to_staging(g, o)
    return g


def test_subjects_visual_item_represents_types(subject_staging):
    out = construct(subject_staging, "29_construct_met_subjects.rq")
    thing1 = URIRef(f"https://aa.perseus.org/id/thing/{sha('met:1')}")
    visual = URIRef(f"https://aa.perseus.org/id/visual/{sha('subjects|met:1')}")
    assert (thing1, CRM.P65_shows_visual_item, visual) in out
    assert (visual, RDF.type, CRM.E36_Visual_Item) in out
    assert len(list(out.objects(visual, LA.represents_instance_of_type))) == 2  # one visual item, two types


def subject_type(key: str) -> URIRef:
    return URIRef(f"https://aa.perseus.org/id/type/subject/{sha(key)}")


def test_subject_types_are_keyed_on_getty_concept_and_keep_their_own_links(subject_staging):
    out = construct(subject_staging, "29_construct_met_subjects.rq")
    horses = subject_type("http://vocab.getty.edu/aat/300250751")  # keyed on the AAT concept, not the term
    men = subject_type("http://vocab.getty.edu/aat/300025928")
    helmets = subject_type("helmets")  # no Getty link: keyed on the lowercased term
    assert set(out.subjects(RDF.type, CRM.E55_Type)) == {horses, men, helmets}
    # links arrive canonical from staging: Getty concept IRIs and Wikidata entity IRIs
    assert (horses, LA.equivalent, URIRef("http://vocab.getty.edu/aat/300250751")) in out
    assert (horses, SKOS.closeMatch, URIRef("http://www.wikidata.org/entity/Q726")) in out
    assert set(out.objects(men, LA.equivalent)) == {URIRef("http://vocab.getty.edu/aat/300025928")}
    assert (helmets, RDFS.label, Literal("Helmets", lang="en")) in out
    assert not list(out.objects(helmets, LA.equivalent)) and not list(out.objects(helmets, SKOS.closeMatch))
    assert not [o for o in out.objects() if isinstance(o, URIRef) and ("/page/aat/" in o or "/wiki/" in o)]


def test_subject_types_merge_variant_terms_and_split_homonyms():
    """Same AAT concept under two terms is one type; one term under two AAT concepts is two."""
    g = Graph()
    met_object_to_staging(g, obj(1, tags=subject_tags(
        ("Horse", "http://vocab.getty.edu/page/aat/300250751", None),
        ("Horses", "http://vocab.getty.edu/page/aat/300250751", None),
        ("Bow", "http://vocab.getty.edu/page/aat/300037216", None),  # the weapon
        ("Bow", "http://vocab.getty.edu/page/aat/300003094", None),  # a ship's bow
    )))
    out = construct(g, "29_construct_met_subjects.rq")
    horse = subject_type("http://vocab.getty.edu/aat/300250751")
    assert set(out.objects(horse, RDFS.label)) == {Literal("Horse", lang="en"), Literal("Horses", lang="en")}
    assert len(set(out.subjects(RDF.type, CRM.E55_Type))) == 3


def test_subjects_ignore_other_sources_and_untagged_objects():
    g = Graph()
    met_object_to_staging(g, obj(5, tags=subject_tags(("Horses", None, None))), source="ham")
    met_object_to_staging(g, obj(6))
    assert len(construct(g, "29_construct_met_subjects.rq")) == 0


def test_subject_links_from_other_getty_vocabularies_are_kept_as_given():
    """The Met's AAT_URL field also holds Iconography Authority (ia) links, which stay page URLs."""
    g = Graph()
    ia = "http://vocab.getty.edu/page/ia/901001938"
    met_object_to_staging(g, obj(1, tags=subject_tags(("Narcissus", ia, None))))
    out = construct(g, "29_construct_met_subjects.rq")
    narcissus = subject_type("narcissus")  # IA has no linked-data concept IRI, so the term is the key
    assert (narcissus, RDFS.seeAlso, URIRef(ia)) in out


def test_no_template_emits_owl_same_as():
    """owl:sameAs is kept only for two records of one physical object (the equivalences graph, written by the
    entity-resolution scripts). Templates link to authorities with la:equivalent, skos:closeMatch or rdfs:seeAlso."""
    g = Graph()
    met_object_to_staging(g, obj(
        1, classification="Vases", constituents=[{"constituentID": 7, "role": "Artist", "name": "Amasis Painter",
                                                  "constituentULAN_URL": ULAN}],
        artistDisplayName="Amasis Painter", artistRole="Artist",
        tags=subject_tags(("Horses", "http://vocab.getty.edu/page/aat/300250751", "https://www.wikidata.org/wiki/Q726"),
                          ("Narcissus", "http://vocab.getty.edu/page/ia/901001938", None))))
    met_object_to_staging(g, obj(2, artistDisplayName="Euphronios", artistRole="Artist",
                                 artistULAN_URL="http://vocab.getty.edu/page/ulan/1"))
    out = Graph()
    for rq in sorted(TEMPLATES.glob("*.rq")):
        out += g.query(rq.read_text()).graph
    assert len(out) > 0
    assert not list(out.triples((None, OWL.sameAs, None)))
    assert list(out.triples((None, LA.equivalent, None)))
