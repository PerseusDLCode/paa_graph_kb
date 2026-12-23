import pytest

from paa_graph_kb.vocabularies.external_iris import (
    canonical_iri,
    getty_object_iri,
    ham_object_iri,
    met_object_iri,
)


@pytest.mark.parametrize(
    "given, expected",
    [
        # Getty concepts: page URLs, https, trailing slash or fragment -> http://vocab.getty.edu/{vocab}/{id}
        ("http://vocab.getty.edu/page/aat/300011443", "http://vocab.getty.edu/aat/300011443"),
        ("https://vocab.getty.edu/aat/300011443", "http://vocab.getty.edu/aat/300011443"),
        ("http://vocab.getty.edu/aat/300011443", "http://vocab.getty.edu/aat/300011443"),
        ("http://vocab.getty.edu/page/ulan/500008500", "http://vocab.getty.edu/ulan/500008500"),
        ("https://vocab.getty.edu/page/tgn/7000874/", "http://vocab.getty.edu/tgn/7000874"),
        ("http://vocab.getty.edu/page/AAT/300011443#x", "http://vocab.getty.edu/aat/300011443"),
        # Iconography Authority has no linked-data form: keep the page URL, http scheme
        ("http://vocab.getty.edu/page/ia/901001938", "http://vocab.getty.edu/page/ia/901001938"),
        ("https://vocab.getty.edu/page/ia/901001938", "http://vocab.getty.edu/page/ia/901001938"),
        ("http://vocab.getty.edu/ia/901001938", "http://vocab.getty.edu/page/ia/901001938"),
        # Wikidata: page, mobile, https, Special:EntityPage, property -> http://www.wikidata.org/entity/{id}
        ("https://www.wikidata.org/wiki/Q726", "http://www.wikidata.org/entity/Q726"),
        ("http://www.wikidata.org/entity/Q726", "http://www.wikidata.org/entity/Q726"),
        ("https://www.wikidata.org/entity/Q726", "http://www.wikidata.org/entity/Q726"),
        ("https://m.wikidata.org/wiki/Q726#sitelinks", "http://www.wikidata.org/entity/Q726"),
        ("https://www.wikidata.org/wiki/Special:EntityPage/Q726", "http://www.wikidata.org/entity/Q726"),
        ("https://www.wikidata.org/wiki/Property:P31", "http://www.wikidata.org/entity/P31"),
        ("  https://www.wikidata.org/wiki/Q726  ", "http://www.wikidata.org/entity/Q726"),
        # Everything else is returned unchanged
        ("https://images.metmuseum.org/CRDImages/gr/original/DP108908.jpg",
         "https://images.metmuseum.org/CRDImages/gr/original/DP108908.jpg"),
        ("https://en.wikipedia.org/wiki/Makron", "https://en.wikipedia.org/wiki/Makron"),
        ("http://viaf.org/viaf/12345", "http://viaf.org/viaf/12345"),
        ("http://vocab.getty.edu/page/cona/700000001", "http://vocab.getty.edu/page/cona/700000001"),
    ],
)
def test_canonical_iri(given, expected):
    assert canonical_iri(given) == expected


def test_museum_object_iris():
    # "Persistent Link" on HAM's page for 292377; objectURL in the Met's API; the id of a Getty record
    assert ham_object_iri(292377) == "https://hvrd.art/o/292377"
    assert met_object_iri(252879) == "https://www.metmuseum.org/art/collection/search/252879"
    assert (getty_object_iri("2bf3260c-4060-4e28-9d6d-1fcdf28fe842")
            == "https://data.getty.edu/museum/collection/object/2bf3260c-4060-4e28-9d6d-1fcdf28fe842")
