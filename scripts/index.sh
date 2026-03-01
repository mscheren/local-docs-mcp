#!/usr/bin/env bash
set -euo pipefail

MODE="${1:-update}"
shift || true

AWS_REGION="${AWS_REGION:-us-east-1}"
AWS_PROFILE="${AWS_PROFILE:-default}"
BEDROCK_EMBED_MODEL_ID="${BEDROCK_EMBED_MODEL_ID:-amazon.titan-embed-text-v2:0}"
BEDROCK_EMBED_DIMS="${BEDROCK_EMBED_DIMS:-1024}"
DOCS_DIR="${DOCS_DIR:-/home/scherenbergm/claude_docs}"
INDEX_DIR="${INDEX_DIR:-$HOME/.local/bedrock_docs_lancedb}"
TABLE_NAME="${TABLE_NAME:-docs}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

export AWS_REGION AWS_PROFILE BEDROCK_EMBED_MODEL_ID BEDROCK_EMBED_DIMS \
       DOCS_DIR INDEX_DIR TABLE_NAME

case "$MODE" in
    update)
        exec uv run --directory "$PROJECT_DIR" python "$PROJECT_DIR/index_docs.py" "$@"
        ;;
    rebuild)
        exec uv run --directory "$PROJECT_DIR" python "$PROJECT_DIR/index_docs.py" --rebuild "$@"
        ;;
    *)
        echo "Usage: $(basename "$0") [update|rebuild] [extra args...]" >&2
        exit 1
        ;;
esac
