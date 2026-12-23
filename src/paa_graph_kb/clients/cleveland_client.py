"""Cleveland Museum of Art Open Access API, version 5 (no key; https://openaccess-api.clevelandart.org/docs/)."""

from __future__ import annotations

import os
from typing import List, Optional

from paa_graph_kb.clients.base_client import Client
from paa_graph_kb.models.cleveland.models import ClevelandArtwork

GREEK_AND_ROMAN_ART = "Greek and Roman Art"
PAGE = 1000  # the API's maximum


class ClevelandClient(Client):
    def __init__(self, cache_dir: Optional[str] = None, use_cache: bool = True) -> None:
        super().__init__(
            "https://openaccess-api.clevelandart.org/api",
            cache_dir=cache_dir or os.getenv("CLEVELAND_OBJ_DIR", "data/cleveland/objects"),
            use_cache=use_cache,
        )

    def artworks(self, department: str = GREEK_AND_ROMAN_ART) -> List[ClevelandArtwork]:
        """Every artwork of a department, or an error: a short answer is never returned as if complete."""
        records: list[dict] = []
        while True:
            data = self._request(
                self._endpoint("artworks"), params={"department": department, "limit": PAGE, "skip": len(records)}
            )
            records += data["data"]
            if not data["data"] or len(records) >= data["info"]["total"]:
                break
        if len(records) != data["info"]["total"]:
            raise RuntimeError(f"{len(records)} records received, {data['info']['total']} expected")
        return [ClevelandArtwork.model_validate(r) for r in records]
