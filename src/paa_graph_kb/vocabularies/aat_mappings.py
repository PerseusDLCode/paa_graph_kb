"""
AAT (Getty Art & Architecture Thesaurus) lookups for HAM and Met terms.

The mappings are the reviewed CSV tables read by ``aat_tables`` (track-a/aat-audit);
this module keeps the lookup functions the harvesters call. Categories: cultures,
materials, techniques, object_types, classifications, all. A museum's own wording, which may be doubtful, is
read by ``wordings``.
"""

from __future__ import annotations

from paa_graph_kb.vocabularies.aat_tables import get_aat_id, get_aat_uri

__all__ = ["get_aat_id", "get_aat_uri"]
