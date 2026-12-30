# PAA Graph Knowledge Base - Makefile
# Consolidates all workflow steps for staging data generation, Linked Art transformation,
# and GraphDB loading.

# Load environment variables from .env file if it exists
-include .env
export

.PHONY: help setup setup-env setup-graphdb ham-harvest staging linkedart-local validate \
	graphdb-load-ham-staging graphdb-run-constructs graphdb-load-ontology local-all clean \
	perseus-json perseus-greek-review perseus-staging-objects perseus-staging-images perseus-staging-all entity-resolution \
	getty-bundle \
	graphdb-load-perseus-staging graphdb-load-perseus-linkedart graphdb-load-links \
	graphdb-load-getty \
	graphdb-ham-all graphdb-perseus-all graphdb-getty-all graphdb-all graphdb-guard \
	met-staging met-entity-resolution equivalences ontology \
	graphdb-load graphdb-load-met graphdb-check cleveland-staging graphdb-load-cleveland \
	snapshot-push snapshot-pull

# Configuration
PYTHON := python
TEMPLATES_DIR := src/paa_graph_kb/resources/templates
ONTOLOGIES_DIR := src/paa_graph_kb/resources/ontologies
SHAPES_FILE := src/paa_graph_kb/shapes/linkedart.ttl
GRAPHDB_ENV := src/paa_graph_kb/graphdb/graphdb_env
CIDOC_CRM_FILE := $(ONTOLOGIES_DIR)/CIDOC_CRM_v7.1.3.rdf
CIDOC_CRM_PC_FILE := $(ONTOLOGIES_DIR)/CIDOC_CRM_v7.1.3_PC.rdf
CIDOC_CRM_SUPP_FILE := $(ONTOLOGIES_DIR)/CIDOC_CRM_v7.1.3_Supplement.rdf

# Data directories
DATA_DIR := data
STAGING_DIR := $(DATA_DIR)/staging
LINKEDART_DIR := $(DATA_DIR)/linkedart
EQUIVALENCES_DIR := $(DATA_DIR)/equivalences

# A checkout of https://github.com/PerseusDLCode/paa_vocabularies: the AAT tables and the links between collections
PAA_VOCABULARIES ?= ../paa_vocabularies
# Where harvest caches and builds are shared (an rclone remote or a local directory)
SNAPSHOT_REMOTE ?= paabox:paa_data

# HAM data files
HAM_STAGING := $(STAGING_DIR)/ham_staging.ttl
HAM_LINKEDART := $(LINKEDART_DIR)/ham_linkedart.ttl

# Perseus data files
# PERSEUS_XML_DIR: original/ in a clone of https://github.com/PerseusDLCode/paa_xml
# (set it in .env or on the command line). PERSEUS_OLD_OBJECTS, if set: an old
# objects.json the regenerated ids must match (see perseus_xml_to_json.py).
PERSEUS_XML_DIR ?=
PERSEUS_OLD_OBJECTS ?=
PERSEUS_OBJECTS_JSON ?= $(DATA_DIR)/perseus/objects.json
PERSEUS_IMAGES_JSON ?= $(DATA_DIR)/perseus/images.json
PERSEUS_OBJECTS_TTL := $(STAGING_DIR)/perseus_objects.ttl
PERSEUS_IMAGES_TTL := $(STAGING_DIR)/perseus_images.ttl
PERSEUS_LINKEDART := $(LINKEDART_DIR)/perseus_linkedart.ttl
PERSEUS_IMAGES_LINKEDART := $(LINKEDART_DIR)/perseus_images_linkedart.ttl

# Getty data files
GETTY_OBJECTS_DIR := $(DATA_DIR)/getty/objects
GETTY_BUNDLE := $(STAGING_DIR)/getty_bundle.json

# Met data files
MET_STAGING := $(STAGING_DIR)/met_staging.ttl
MET_LINKEDART := $(LINKEDART_DIR)/met_linkedart.ttl

# Cleveland data files
CLEVELAND_STAGING := $(STAGING_DIR)/cleveland_staging.ttl
CLEVELAND_LINKEDART := $(LINKEDART_DIR)/cleveland_linkedart.ttl

# Links between collections: sources, reviewed in paa_vocabularies. No build rewrites them;
# entity-resolution and met-entity-resolution do, when run by name.
PERSEUS_HAM_LINKS := $(PAA_VOCABULARIES)/perseus_ham_links.ttl
PERSEUS_GETTY_LINKS := $(PAA_VOCABULARIES)/perseus_getty_links.ttl
PERSEUS_MET_LINKS := $(PAA_VOCABULARIES)/perseus_met_links.ttl
EQUIVALENCES := $(EQUIVALENCES_DIR)/equivalences.ttl

# The ontology graph's one file (CIDOC-CRM and companions, merged)
ONTOLOGY_TTL := $(DATA_DIR)/ontology/cidoc_crm.ttl

# GraphDB loads: every graph through the loader, by its name in graphs.toml
LOADER := $(PYTHON) -m paa_graph_kb.graphdb.loader

# Legacy aliases for backwards compatibility
STAGING_FILE := $(HAM_STAGING)
LINKEDART_FILE := $(HAM_LINKEDART)

# Where ham-harvest puts Harvard's ancient department. make staging reads OBJ_DIR (default data/ham/objects):
# once a new harvest is checked, move it there.
HAM_HARVEST_DIR ?= $(DATA_DIR)/ham/objects_new

# Default target - show help
help:
	@echo "PAA Graph Knowledge Base - Available Make Targets"
	@echo "=================================================="
	@echo ""
	@echo "Setup:"
	@echo "  make setup               - Install package with PDM"
	@echo "  make setup-env           - Copy dotenv template to .env"
	@echo "  make setup-graphdb       - Copy graphdb_env.example to graphdb_env"
	@echo ""
	@echo "Data Generation:"
	@echo "  make ham-harvest         - Fetch Harvard's ancient department into HAM_HARVEST_DIR"
	@echo "  make staging             - Generate HAM staging from the cached objects in OBJ_DIR"
	@echo "  make perseus-json        - Regenerate Perseus JSON from the XML (needs PERSEUS_XML_DIR)"
	@echo "  make perseus-greek-review - Greek conversion review workbook (needs PERSEUS_XML_DIR)"
	@echo "  make perseus-staging-all - Generate Perseus staging (objects + images)"
	@echo "  make linkedart-local     - Transform all staging to Linked Art (rdflib)"
	@echo "  make entity-resolution   - Generate Perseus-HAM links"
	@echo "  make getty-bundle        - Bundle cached Getty JSON-LDs into single file"
	@echo "  make met-staging         - Stage the Met API cache"
	@echo "  make cleveland-staging   - Harvest Cleveland's Greek and Roman art and stage it"
	@echo "  make equivalences        - Merge the Perseus-HAM, -Getty and -Met links into one file"
	@echo "  make snapshot-push       - Share harvest caches and built graphs (SNAPSHOT_REMOTE)"
	@echo "  make snapshot-pull       - Fetch them (SNAPSHOT=..., FORCE=1)"
	@echo "  make ontology            - Merge CIDOC-CRM and companions into one file"
	@echo ""
	@echo "GraphDB Loading (each replaces a graph with its file; see src/paa_graph_kb/graphdb/graphs.toml):"
	@echo "  make graphdb-load GRAPHS=\"a b\"     - Load graphs by name (python -m paa_graph_kb.graphdb.manifest list)"
	@echo "  make graphdb-check GRAPHS=\"a b\"    - Run the pre-load checks only"
	@echo "  make graphdb-load-ontology           - Load CIDOC-CRM ontology"
	@echo "  make graphdb-load-ham-staging        - Load HAM staging"
	@echo "  make graphdb-load-perseus-staging    - Load Perseus staging (objects and images)"
	@echo "  make graphdb-load-perseus-linkedart  - Load Perseus Linked Art (objects and images)"
	@echo "  make graphdb-load-met                - Load Met staging and Linked Art"
	@echo "  make graphdb-load-getty              - Load Getty Linked Art (JSON-LD)"
	@echo "  make graphdb-load-links              - Load the equivalences graph"
	@echo "  make graphdb-run-constructs          - DISABLED (see docs/forum.org, process/reproducible-graph-builds)"
	@echo ""
	@echo "Complete Workflows:"
	@echo "  make graphdb-ham-all                 - DISABLED (see docs/forum.org, process/reproducible-graph-builds)"
	@echo "  make graphdb-perseus-all             - Load Perseus data"
	@echo "  make graphdb-getty-all               - Load Getty data"
	@echo "  make graphdb-all                     - Load every graph not locked for the repository"

setup:
	@echo "Installing paa_graph_kb package..."
	pdm install

setup-env:
	@if [ -f ".env" ]; then echo ".env exists."; else cp dotenv .env; echo "Created .env"; fi

setup-graphdb:
	@if [ -f "$(GRAPHDB_ENV)" ]; then echo "$(GRAPHDB_ENV) exists."; else cp src/paa_graph_kb/graphdb/graphdb_env.example $(GRAPHDB_ENV); echo "Created $(GRAPHDB_ENV)"; fi

# HAM: fetch the ancient department into HAM_HARVEST_DIR (needs HAM_APIKEY)
ham-harvest:
	$(PYTHON) -m paa_graph_kb.harvesters.ham_harvester --cache-dir $(HAM_HARVEST_DIR)

# HAM Staging, from the cached objects in OBJ_DIR
staging: $(HAM_STAGING)
$(HAM_STAGING):
	@mkdir -p $(STAGING_DIR)
	$(PYTHON) -m paa_graph_kb.cli.staging_loader --out $(HAM_STAGING)

# Perseus JSON, from the original XML (agenda: track-a/perseus-json-encoding)
perseus-json:
	@test -n "$(PERSEUS_XML_DIR)" || { echo "❌ Set PERSEUS_XML_DIR to original/ in a clone of PerseusDLCode/paa_xml" >&2; exit 1; }
	$(PYTHON) -m paa_graph_kb.cli.perseus_xml_to_json \
		--xml-dir $(PERSEUS_XML_DIR) \
		--out-dir $(DATA_DIR)/perseus \
		$(if $(PERSEUS_OLD_OBJECTS),--check-ids $(PERSEUS_OLD_OBJECTS),)

# Review workbook for the Greek conversion (agenda: track-a/perseus-greek-unicode)
perseus-greek-review:
	@test -n "$(PERSEUS_XML_DIR)" || { echo "❌ Set PERSEUS_XML_DIR to original/ in a clone of PerseusDLCode/paa_xml" >&2; exit 1; }
	$(PYTHON) -m paa_graph_kb.utils.perseus_greek_review \
		--xml-dir $(PERSEUS_XML_DIR) \
		--out $(DATA_DIR)/reports/perseus_greek_review.xlsx
	$(PYTHON) -m paa_graph_kb.utils.perseus_greek_review \
		--xml-dir $(PERSEUS_XML_DIR) --psi-only \
		--out $(DATA_DIR)/reports/perseus_greek_review_psi.xlsx

# Perseus Staging
perseus-staging-objects: $(PERSEUS_OBJECTS_JSON)
	@mkdir -p $(STAGING_DIR)
	$(PYTHON) -m paa_graph_kb.cli.perseus_staging_loader \
		--objects $(PERSEUS_OBJECTS_JSON) \
		--out-objects $(PERSEUS_OBJECTS_TTL)

perseus-staging-images: $(PERSEUS_IMAGES_JSON)
	@mkdir -p $(STAGING_DIR)
	$(PYTHON) -m paa_graph_kb.cli.perseus_staging_loader \
		--images $(PERSEUS_IMAGES_JSON) \
		--out-images $(PERSEUS_IMAGES_TTL)

perseus-staging-all: perseus-staging-objects perseus-staging-images

# Getty Bundle
getty-bundle: $(GETTY_BUNDLE)
$(GETTY_BUNDLE):
	@echo "Bundling Getty JSON-LD files..."
	@mkdir -p $(STAGING_DIR)
	$(PYTHON) -m paa_graph_kb.utils.bundle_jsonld \
		--input-dir $(GETTY_OBJECTS_DIR) \
		--output $(GETTY_BUNDLE)

# Met: staging from the API cache (MET_OBJ_DIR), Linked Art from staging
met-staging: $(MET_STAGING)
$(MET_STAGING):
	@mkdir -p $(STAGING_DIR)
	$(PYTHON) -m paa_graph_kb.utils.met_staging_from_cache --out $(MET_STAGING)

$(MET_LINKEDART): $(MET_STAGING)
	@mkdir -p $(LINKEDART_DIR)
	$(PYTHON) -m paa_graph_kb.run_constructs \
		--staging $(MET_STAGING) \
		--templates $(TEMPLATES_DIR) \
		--out $(MET_LINKEDART)

# Cleveland: staging from the API (cached in CLEVELAND_OBJ_DIR), Linked Art from staging
cleveland-staging: $(CLEVELAND_STAGING)
$(CLEVELAND_STAGING):
	@mkdir -p $(STAGING_DIR)
	$(PYTHON) -m paa_graph_kb.harvesters.cleveland_harvester --out $(CLEVELAND_STAGING)

$(CLEVELAND_LINKEDART): $(CLEVELAND_STAGING)
	@mkdir -p $(LINKEDART_DIR)
	$(PYTHON) -m paa_graph_kb.run_constructs \
		--staging $(CLEVELAND_STAGING) \
		--templates $(TEMPLATES_DIR) \
		--out $(CLEVELAND_LINKEDART)

# Entity Resolution (Perseus <-> Met)
# Rewrites the links in the paa_vocabularies checkout; review the diff there
met-entity-resolution: $(PERSEUS_OBJECTS_TTL) $(MET_STAGING)
	$(PYTHON) -m paa_graph_kb.utils.met_entity_resolution \
		--perseus-staging $(PERSEUS_OBJECTS_TTL) \
		--met-staging $(MET_STAGING) \
		--out $(PERSEUS_MET_LINKS) \
		--unmatched $(PAA_VOCABULARIES)/perseus_met_unmatched.txt

# The equivalences graph's one file: every links file, merged
equivalences: $(EQUIVALENCES)
$(EQUIVALENCES): $(PERSEUS_HAM_LINKS) $(PERSEUS_GETTY_LINKS) $(PERSEUS_MET_LINKS)
	@mkdir -p $(EQUIVALENCES_DIR)
	$(PYTHON) -m paa_graph_kb.utils.merge_rdf --out $@ $^

# The ontology graph's one file
ontology: $(ONTOLOGY_TTL)
$(ONTOLOGY_TTL): $(CIDOC_CRM_FILE) $(CIDOC_CRM_PC_FILE) $(CIDOC_CRM_SUPP_FILE)
	$(PYTHON) -m paa_graph_kb.utils.merge_rdf --out $@ $^

# Entity Resolution (Perseus <-> HAM)
entity-resolution: $(PERSEUS_OBJECTS_TTL) $(HAM_STAGING)
	$(PYTHON) -m paa_graph_kb.cli.entity_resolution \
		--perseus-staging $(PERSEUS_OBJECTS_TTL) \
		--ham-staging $(HAM_STAGING) \
		--out $(PERSEUS_HAM_LINKS)

# Linked Art Transformation (Perseus & HAM)
linkedart-local: $(HAM_LINKEDART) $(PERSEUS_LINKEDART)

$(HAM_LINKEDART): $(HAM_STAGING)
	@mkdir -p $(LINKEDART_DIR)
	$(PYTHON) -m paa_graph_kb.run_constructs \
		--staging $(HAM_STAGING) \
		--templates $(TEMPLATES_DIR) \
		--out $(HAM_LINKEDART)

$(PERSEUS_LINKEDART): $(PERSEUS_OBJECTS_TTL)
	@mkdir -p $(LINKEDART_DIR)
	$(PYTHON) -m paa_graph_kb.run_constructs \
		--staging $(PERSEUS_OBJECTS_TTL) \
		--templates $(TEMPLATES_DIR) \
		--out $(PERSEUS_LINKEDART)

# GraphDB: every load goes through the loader (src/paa_graph_kb/graphdb/loader.py),
# which checks the file, replaces the graph (never appends), verifies the count
# and logs the load. Graph names and files: src/paa_graph_kb/graphdb/graphs.toml.
graphdb-load: $(GRAPHDB_ENV)
	@test -n "$(GRAPHS)" || { echo "❌ Set GRAPHS to graph names from graphs.toml" >&2; exit 1; }
	$(LOADER) load $(GRAPHS)

graphdb-check:
	@test -n "$(GRAPHS)" || { echo "❌ Set GRAPHS to graph names from graphs.toml" >&2; exit 1; }
	$(LOADER) check $(GRAPHS)

graphdb-load-ontology: $(ONTOLOGY_TTL) $(GRAPHDB_ENV)
	$(LOADER) load ontology

graphdb-load-ham-staging: $(HAM_STAGING) $(GRAPHDB_ENV)
	$(LOADER) load ham-staging

# Guard (agenda: process/graphdb-guard-unsafe-targets). Listed first among the prerequisites below so it
# stops make before anything else runs; remove it when process/rebuild-ham-graph lands.
graphdb-guard:
	@echo "❌ graphdb-run-constructs and graphdb-ham-all are disabled. They run every template against the whole GraphDB repository and append the results to the HAM graph, which already holds Perseus data this way (see docs/forum.org, process/reproducible-graph-builds). Load graphs with make graphdb-load GRAPHS=..." >&2
	@exit 1

graphdb-run-constructs: graphdb-guard $(GRAPHDB_ENV)
	@bash src/paa_graph_kb/graphdb/run_constructs.sh $(TEMPLATES_DIR)

graphdb-ham-all: graphdb-guard graphdb-load-ham-staging graphdb-run-constructs

graphdb-load-perseus-staging: $(PERSEUS_OBJECTS_TTL) $(PERSEUS_IMAGES_TTL) $(GRAPHDB_ENV)
	$(LOADER) load perseus-staging perseus-images-staging

graphdb-load-perseus-linkedart: $(PERSEUS_LINKEDART) $(PERSEUS_IMAGES_LINKEDART) $(GRAPHDB_ENV)
	$(LOADER) load perseus-linkedart perseus-images-linkedart

$(PERSEUS_IMAGES_LINKEDART): $(PERSEUS_IMAGES_TTL)
	@echo "Building Perseus images Linked Art from staging..."
	@mkdir -p $(LINKEDART_DIR)
	$(PYTHON) -m paa_graph_kb.run_constructs \
		--staging $(PERSEUS_IMAGES_TTL) \
		--templates $(TEMPLATES_DIR) \
		--out $(PERSEUS_IMAGES_LINKEDART)
	@echo "✅ Generated $(PERSEUS_IMAGES_LINKEDART)"

graphdb-perseus-all: graphdb-load-perseus-staging graphdb-load-perseus-linkedart

graphdb-load-met: $(MET_STAGING) $(MET_LINKEDART) $(GRAPHDB_ENV)
	$(LOADER) load met-staging met-linkedart

graphdb-load-cleveland: $(CLEVELAND_STAGING) $(CLEVELAND_LINKEDART) $(GRAPHDB_ENV)
	$(LOADER) load cleveland-staging cleveland-linkedart

graphdb-load-getty: $(GETTY_BUNDLE) $(GRAPHDB_ENV)
	$(LOADER) load getty

graphdb-getty-all: getty-bundle graphdb-load-getty

graphdb-load-links: $(EQUIVALENCES) $(GRAPHDB_ENV)
	$(LOADER) load equivalences

# Every graph that graphs.toml does not lock for the repository
graphdb-all: $(GRAPHDB_ENV)
	$(LOADER) load --all

clean:
	rm -rf $(STAGING_DIR) $(LINKEDART_DIR)
	rm -f $(EQUIVALENCES)

# Shared snapshots: dated, never overwritten (process/harvest-snapshots)
snapshot-push:
	$(PYTHON) -m paa_graph_kb.snapshots push --remote $(SNAPSHOT_REMOTE)

# Latest of everything, or SNAPSHOT=builds/2026-12-29-abc1234; FORCE=1 to overwrite local files that differ
snapshot-pull:
	$(PYTHON) -m paa_graph_kb.snapshots pull --remote $(SNAPSHOT_REMOTE) \
		$(if $(SNAPSHOT),--snapshot $(SNAPSHOT)) $(if $(FORCE),--force)
