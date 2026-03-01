AWS_REGION          ?= us-east-1
AWS_PROFILE         ?= default
BEDROCK_EMBED_MODEL ?= amazon.titan-embed-text-v2:0
BEDROCK_EMBED_DIMS  ?= 1024
DOCS_DIR            ?= $(HOME)/claude_docs
INDEX_DIR           ?= $(HOME)/.local/bedrock_docs_lancedb
TABLE_NAME          ?= docs

EXPORT_VARS := AWS_REGION=$(AWS_REGION) \
               AWS_PROFILE=$(AWS_PROFILE) \
               BEDROCK_EMBED_MODEL_ID=$(BEDROCK_EMBED_MODEL) \
               BEDROCK_EMBED_DIMS=$(BEDROCK_EMBED_DIMS) \
               DOCS_DIR=$(DOCS_DIR) \
               INDEX_DIR=$(INDEX_DIR) \
               TABLE_NAME=$(TABLE_NAME)

.PHONY: index-rebuild index-update

## Drop and re-index all documents from scratch.
index-rebuild:
	$(EXPORT_VARS) uv run python index_docs.py --rebuild

## Append documents not yet indexed (faster on subsequent runs).
index-update:
	$(EXPORT_VARS) uv run python index_docs.py
