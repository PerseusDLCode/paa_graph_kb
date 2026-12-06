"""
Check that every IRI in a graph will survive a strict RDF parser.

GraphDB (RDF4J) rejects IRIs that rdflib accepts, and rdflib silently
resolves a relative IRI against the file it parsed (the Met load,
2026-12-02: ``]`` in an image URL; "(not assigned)" turned into a
``file:`` IRI). An IRI passes if it is absolute http(s) and has no
character RFC 3987 forbids: controls, space, ``<>"{}|\\^``` anywhere,
``[ ]`` outside the host. Used before every GraphDB load
(graphdb/loader.py) and by track-a/shacl-coverage.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from rdflib import Graph, URIRef

SCHEMES = ("http", "https")
_FORBIDDEN = re.compile(r'[\x00-\x20\x7f<>"{}|\\^`]')


def iri_problem(iri: str) -> str | None:
    """Why ``iri`` would be rejected, or None if it is fine."""
    scheme, sep, _ = iri.partition(":")
    if not sep or not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*", scheme):
        return "relative IRI"
    if scheme.lower() not in SCHEMES:
        return f"scheme {scheme}:"
    m = _FORBIDDEN.search(iri)
    if m:
        return f"forbidden character {m.group(0)!r}"
    parts = urlsplit(iri)
    if any(c in s for c in "[]" for s in (parts.path, parts.query, parts.fragment)):
        return "[ or ] outside the host"
    return None


def check_iris(terms: Iterable[object]) -> dict[str, list[str]]:
    """Problems found, as {problem: [IRIs]} (each IRI once)."""
    found: dict[str, list[str]] = {}
    seen: set[str] = set()
    for term in terms:
        if isinstance(term, URIRef) and term not in seen:
            seen.add(term)
            problem = iri_problem(str(term))
            if problem:
                found.setdefault(problem, []).append(str(term))
    return found


def check_graph(graph: Graph) -> dict[str, list[str]]:
    """IRI problems in every subject, predicate and object of ``graph``."""
    return check_iris(term for triple in graph for term in triple)
