"""
Parse RDF files for loading, without rdflib changing what they say.

Importing this module turns off rdflib's literal normalization, which
would otherwise rewrite lexical forms on parse ("01"^^xsd:integer becomes
"1"; a malformed "true "^^xsd:boolean becomes "false"). Every parse that
feeds a load goes through ``parse_graph``, which sets the flag again
because pyshacl's validate() restores it to True.

JSON-LD files that name a Linked Art @context by URL get the committed
copy in graphdb/contexts/ instead of a fetch on every parse.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import rdflib
from rdflib import Graph

rdflib.NORMALIZE_LITERALS = False

CONTEXT_DIR = Path(__file__).resolve().parent.parent / "graphdb" / "contexts"
LOCAL_CONTEXTS = {
    "https://static.getty.edu/contexts/linked.art/ns/v1.1.0/linked-art.json": "linked-art-v1.1.0.json",
}


def _inline_contexts(doc: Any, cache: dict[str, Any]) -> None:
    """Replace known context URLs, in a document or a list of them, with the local copy."""
    for item in doc if isinstance(doc, list) else [doc]:
        ctx = item.get("@context") if isinstance(item, dict) else None
        if isinstance(ctx, str) and ctx in LOCAL_CONTEXTS:
            if ctx not in cache:
                text = (CONTEXT_DIR / LOCAL_CONTEXTS[ctx]).read_text(encoding="utf-8")
                cache[ctx] = json.loads(text)["@context"]
            item["@context"] = cache[ctx]


def parse_graph(path: Path, rdf_format: str) -> Graph:
    # pyshacl's validate() sets the flag back to True when it finishes, so
    # setting it once at import is not enough for a run that loads several graphs.
    rdflib.NORMALIZE_LITERALS = False
    graph = Graph()
    if rdf_format == "json-ld":
        doc = json.loads(path.read_text(encoding="utf-8"))
        _inline_contexts(doc, {})
        graph.parse(data=json.dumps(doc), format="json-ld")
    else:
        graph.parse(path, format=rdf_format)
    return graph
