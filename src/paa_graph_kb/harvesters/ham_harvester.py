"""
Fetch every object of Harvard's ancient department, with and without pictures (track-a/harvest-ham-ancient).

    python -m paa_graph_kb.harvesters.ham_harvester --cache-dir data/ham/objects_ancient

This only fills the cache; cli/staging_loader.py makes staging from it. Give each harvest a directory of its
own: pages of two searches must not be mixed. A page already in the directory is not asked for again, so an
interrupted harvest goes on where it stopped. The harvest fails unless it has as many distinct objects as the
API counted at its start.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from paa_graph_kb.clients.ham_client import HAMClient

DEPARTMENT = "Department of Ancient and Byzantine Art & Numismatics"
# fields=*: list pages otherwise leave out places, terms and titles. The sort order keeps paging from
# repeating or skipping objects.
SEARCH = {"q": f'department:"{DEPARTMENT}"', "fields": "*", "sort": "objectid", "sortorder": "asc"}


def harvest(client: HAMClient) -> int:
    """Fetch the department into the client's cache; the number of objects."""
    ids: list[int] = []
    total = None
    for page in client._iter_pages("object", SEARCH, size=100):
        if total is None:
            total = page["info"]["totalrecords"]
        ids += [r["objectid"] for r in page["records"]]
        if page["info"]["page"] % 20 == 0:
            print(f"   {len(ids):,} of {total:,}", flush=True)
    if not len(ids) == len(set(ids)) == total:
        raise ValueError(f"The API counted {total} objects; fetched {len(ids)}, {len(set(ids))} of them distinct")
    return total


def main() -> None:
    ap = argparse.ArgumentParser(description="Fetch Harvard's ancient department into a cache directory.")
    ap.add_argument("--cache-dir", type=Path, required=True)
    args = ap.parse_args()
    print(f"✅ {harvest(HAMClient(cache_dir=str(args.cache_dir))):,} objects in {args.cache_dir}")


if __name__ == "__main__":
    main()
