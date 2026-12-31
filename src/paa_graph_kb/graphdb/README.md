# GraphDB Integration — HAM & Perseus Data

This directory contains scripts and configuration for loading data into GraphDB,
organizing data into named graphs for HAM, Perseus, and entity equivalences.

## Quick start (local dev with rdflib)
1) Generate staging from HAM:
```bash
make staging HAM_APIKEY=your_key
```
2) Build Linked Art:
```bash
make linkedart-local
```
3) Validate:
```bash
make validate
```

## GraphDB Setup

### 1. Configure GraphDB Connection
```bash
# Already configured if you've run make setup-graphdb
# Otherwise, copy the example:
cp src/paa_graph_kb/graphdb/graphdb_env.example src/paa_graph_kb/graphdb/graphdb_env
# Edit graphdb_env to set GRAPHDB_BASE, REPOSITORY
```

### 2. Named Graphs

Every named graph is loaded from exactly one file, listed in
[graphs.toml](graphs.toml) with the Make target that builds it. Files are the
record; GraphDB is a disposable copy (docs/forum.org,
process/reproducible-graph-builds). To see them:

```bash
python -m paa_graph_kb.graphdb.manifest list
python -m paa_graph_kb.graphdb.manifest iri perseus-staging    # one graph's IRI
```

Graph IRIs follow `https://aa.perseus.org/graph/{layer}/{source}`: `staging/HAM`,
`staging/Perseus`, `staging/Perseus-images`, `staging/Met`, `linkedart/HAM`,
`linkedart/Perseus`, `linkedart/Perseus-images`, `linkedart/Met`, plus `graph/equivalences` (identity links
between collections), `urn:graph:getty` (Getty Linked Art) and the ontology graph
`http://www.cidoc-crm.org/cidoc-crm/`. `graphdb_env` holds only the connection
(`GRAPHDB_BASE`, `REPOSITORY`).

## Loading Data to GraphDB

Every load goes through the loader, which for each graph:

1. refuses a graph that `graphs.toml` marks `locked` for the repository (today
   `ham-linkedart` in `demo`, where it also holds Perseus data; see the manifest);
2. parses the file and stops on any IRI a strict parser rejects, and on SHACL
   violations where the manifest names shapes;
3. replaces the graph with a Graph Store Protocol `PUT` (never appends);
4. checks that the graph's triple count equals the file's;
5. appends a line to the load log (`$PAA_LOAD_LOG`, default
   `data/graphdb_load_log.jsonl`): graph, file, SHA-256 of the sorted N-Triples,
   triple count, git commit, time, and what the file was built from.

Each build writes a record beside its file, `<file>.built_from.json`: the file's own SHA-256
and that of the harvest cache or staging file it was made from; and, if the build reads them
(staging and Linked Art do, Getty's bundle does not), the hash of the AAT tables and the
`paa_vocabularies` commit. The loader follows these hashes
from the graph's file to its staging file to the cache, and logs:

- `cache_sha256`: the SHA-256 of the cache's `CONTENTS`, whichever folder the cache was in;
- `snapshot`: the folder on the shared store with that content, if it was pushed or pulled
  here (`data/snapshots.json`); otherwise null, and the hash still finds the folder later;
- `tables`: the hash and commit of the AAT tables that this file was built with. Linked Art and its
  staging file each have their own; null for files from before staging recorded it.

The first two are null if a record is missing or a file is not the one recorded: rebuild
it. There is no record of a build with `--limit`, `--enrich-persons` or `--no-cache`, or if the
cache changed meanwhile. Records travel with a build snapshot. Perseus, the equivalences
and the ontology have no harvest snapshot.

```bash
make graphdb-load GRAPHS="perseus-staging perseus-linkedart"   # by name
make graphdb-check GRAPHS=met-linkedart                        # checks only
make graphdb-all                                               # every graph not locked there
make graphdb-load-perseus-staging                              # named targets build the file first
```

or directly: `python -m paa_graph_kb.graphdb.loader load NAME ...`.

## Querying Multi-Source Data

### Query across all graphs:
```sparql
SELECT ?g (COUNT(*) AS ?count)
WHERE {
  GRAPH ?g { ?s ?p ?o }
}
GROUP BY ?g
ORDER BY ?g
```

### Find linked entities (using owl:sameAs):
```sparql
PREFIX owl: <http://www.w3.org/2002/07/owl#>

SELECT ?perseus ?ham
WHERE {
  GRAPH <https://aa.perseus.org/graph/equivalences> {
    ?perseus owl:sameAs ?ham .
    FILTER(CONTAINS(STR(?perseus), "perseus"))
  }
}
LIMIT 10
```

### Get combined data for a matched object:
```sparql
PREFIX owl: <http://www.w3.org/2002/07/owl#>
PREFIX crm: <http://www.cidoc-crm.org/cidoc-crm/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?obj ?label ?source ?graph
WHERE {
  # Find equivalence
  GRAPH <https://aa.perseus.org/graph/equivalences> {
    ?perseus_obj owl:sameAs ?ham_obj .
  }

  # Get data from both sources
  VALUES ?obj { ?perseus_obj ?ham_obj }
  GRAPH ?graph {
    ?obj rdfs:label ?label .
  }

  BIND(IF(CONTAINS(STR(?graph), "Perseus"), "Perseus", "HAM") AS ?source)
}
LIMIT 20
```

## Design Principles
- Deterministic IRIs with SHA256 of salient keys
- No blank nodes for appellations/notes (mint by value)
- Multi-graph organization for source separation
- Entity resolution via owl:sameAs (records of the same object only; authority links use la:equivalent)

## Next Steps
- owl:sameAs reasoning is disabled in the `demo`, `paa_dev` and `paa` repositories (RDFS-Plus (Optimized); config in `config/graphdb/`); see docs/GRAPHDB_INFERENCING.md for the trade-offs of enabling it
- Add reconciliation for external AAT/Geonames alignment
- Expand entity resolution to other institutions (Boston, Cleveland, etc.)
