"""
Canonical IRIs for external authorities (Getty vocabularies, Wikidata).

Sources hand us web-page URLs ("http://vocab.getty.edu/page/aat/300011443",
"https://www.wikidata.org/wiki/Q726") where the concept or entity IRI is meant. Equivalence
links only join on identical IRIs, so every harvester passes external URLs through
``canonical_iri`` at staging time.

Canonical forms are the ones each vocabulary publishes in its own RDF (checked 2026-12-02):
  - Getty AAT, ULAN, TGN: http://vocab.getty.edu/{aat,ulan,tgn}/{id}
  - Wikidata:             http://www.wikidata.org/entity/{Q|P|L}{id}

Getty's Iconography Authority (IA) has no linked-data form: http://vocab.getty.edu/ia/{id}
returns 404 and IA concepts are absent from Getty's SPARQL endpoint, while the /page/ia/ URL
redirects to an HTML record. IA links are therefore left as the web-page URLs they are, with
only the scheme made consistent. Anything else is returned unchanged.
"""
from __future__ import annotations

import re
from urllib.parse import quote

_GETTY_CONCEPT = re.compile(r"^https?://vocab\.getty\.edu/(?:page/)?(aat|ulan|tgn)/(\d+)/?(?:[?#].*)?$", re.I)
_GETTY_IA_PAGE = re.compile(r"^https?://vocab\.getty\.edu/(?:page/)?ia/(\d+)/?(?:[?#].*)?$", re.I)
_WIKIDATA = re.compile(
    r"^https?://(?:www\.|m\.)?wikidata\.org/(?:wiki/(?:Property:|Lexeme:)?|entity/|wiki/Special:EntityPage/)"
    r"([QPL]\d+)/?(?:[?#].*)?$",
    re.I,
)


def canonical_iri(url: str) -> str:
    """Return the canonical IRI for a Getty or Wikidata URL; return any other URL unchanged."""
    text = url.strip()
    if m := _GETTY_CONCEPT.match(text):
        return f"http://vocab.getty.edu/{m.group(1).lower()}/{m.group(2)}"
    if m := _GETTY_IA_PAGE.match(text):
        return f"http://vocab.getty.edu/page/ia/{m.group(1)}"
    if m := _WIKIDATA.match(text):
        return f"http://www.wikidata.org/entity/{m.group(1).upper()}"
    return text


def cleveland_object_iri(accession_number: str) -> str:
    """The address the Cleveland Museum of Art publishes for an object, used as the object's IRI."""
    return f"https://clevelandart.org/art/{quote(accession_number)}"


def ham_object_iri(objectid: int) -> str:
    """The "Persistent Link" on the Harvard Art Museums' page for an object, used as the object's IRI."""
    return f"https://hvrd.art/o/{objectid}"


def met_object_iri(object_id: int) -> str:
    """The Met's address for an object, exactly as the API gives it in objectURL, used as the object's IRI."""
    return f"https://www.metmuseum.org/art/collection/search/{object_id}"


def getty_object_iri(uuid: str) -> str:
    """The IRI the Getty Museum gives an object in its own linked data."""
    return f"https://data.getty.edu/museum/collection/object/{uuid}"
