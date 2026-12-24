"""
AAT (Getty Art & Architecture Thesaurus) lookups for HAM and Met terms.

The mappings are the reviewed CSV tables read by ``aat_tables`` (track-a/aat-audit);
this module keeps the lookup functions the harvesters call. Categories: cultures,
materials, techniques, object_types, classifications, all.
"""

from __future__ import annotations

import re

from paa_graph_kb.vocabularies.aat_tables import get_aat_id, get_aat_uri

__all__ = ["get_aat_id", "get_aat_uri", "linkable"]

# No AAT link for doubtful terms, nor for those the tables would link wrongly because only a shorter term is
# in them: "South Italian" (to modern Italian), "Graeco-Persian" (to Persian), "Indo-Greek" (to Greek),
# electrum (to silver), "Electrotype of gold original" (to gold).
_NO_LINK = re.compile(r"\?|\bor\b|\bpossibly\b|south italian|gra?eco-|indo-greek|electrum|electrotype", re.I)


def linkable(term: str | None) -> str:
    """The term if it may be looked up, else "". The museum's wording is staged either way."""
    return "" if not term or _NO_LINK.search(term) else term
