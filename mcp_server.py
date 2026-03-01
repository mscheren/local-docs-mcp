"""MCP server exposing semantic search over a local LanceDB document index.

The index is built by :mod:`index_docs`. At import time the module establishes
a Bedrock Runtime client and a LanceDB connection using environment variables.

Environment variables:
    AWS_PROFILE: Optional AWS profile name.
    AWS_REGION: AWS region for the Bedrock client (required).
    INDEX_DIR: Path to the LanceDB index directory (required).
    TABLE_NAME: LanceDB table to query (default: ``docs``).
    DOCS_DIR: Root documents directory used to compute relative paths in results.
    BEDROCK_EMBED_MODEL_ID: Bedrock embedding model ID.
    BEDROCK_EMBED_DIMS: Embedding dimensionality (default: ``1024``).
"""
import os
from pathlib import Path
from typing import Any, Dict

import boto3
import lancedb
from mcp.server.fastmcp import FastMCP

from bedrock import bedrock_embed

mcp = FastMCP("Local Docs Search (Bedrock + LanceDB)", json_response=True)

# Module-level client and DB caching — initialised once at import time.
_session = boto3.Session(
    profile_name=os.environ.get("AWS_PROFILE"),
    region_name=os.environ["AWS_REGION"],
)
_bedrock = _session.client("bedrock-runtime")
_db = lancedb.connect(os.path.expanduser(os.environ["INDEX_DIR"]))


def get_table():
    """Open the configured LanceDB table.

    The table name is read from the ``TABLE_NAME`` environment variable,
    defaulting to ``docs``.

    Returns:
        The open LanceDB table.
    """
    table_name = os.environ.get("TABLE_NAME", "docs")
    return _db.open_table(table_name)


@mcp.tool()
def docs_search(query: str, top_k: int = 8, max_chars: int = 900) -> Dict[str, Any]:
    """Perform a semantic search over the local document index.

    Embeds *query* via Bedrock, runs an approximate nearest-neighbour search
    against the LanceDB table, and returns the top results with their source
    paths and text excerpts.

    Args:
        query: Natural-language search query.
        top_k: Maximum number of results to return.
        max_chars: Maximum number of excerpt characters per result.

    Returns:
        A dict with keys ``query``, ``top_k``, and ``results``. Each entry in
        ``results`` contains ``source_path``, ``chunk_id``, ``distance``, and
        ``excerpt``.
    """
    tbl = get_table()
    qvec = bedrock_embed(query, _bedrock)

    results = tbl.search(qvec).distance_type("dot").limit(top_k).to_list()

    docs_root = Path(os.environ.get("DOCS_DIR", ""))

    formatted = []
    for r in results:
        text = (r.get("text") or "").strip()

        rel = Path(r.get("source_path", ""))
        if docs_root and rel.is_absolute():
            try:
                rel = rel.relative_to(docs_root)
            except ValueError:
                pass

        formatted.append(
            {
                "source_path": str(rel),
                "chunk_id": r.get("chunk_id"),
                "distance": r.get("_distance"),
                "excerpt": text[:max_chars] + ("..." if len(text) > max_chars else ""),
            }
        )

    return {"query": query, "top_k": top_k, "results": formatted}


@mcp.tool()
def docs_stats() -> Dict[str, Any]:
    """Return basic statistics about the local document index.

    Returns:
        A dict with keys ``index_dir``, ``table_name``, ``row_count``,
        ``embed_model``, and ``dims``. ``row_count`` is ``None`` if the count
        cannot be determined.
    """
    tbl = get_table()
    try:
        count = tbl.count_rows()
    except Exception:
        count = None

    return {
        "index_dir": os.environ["INDEX_DIR"],
        "table_name": os.environ.get("TABLE_NAME", "docs"),
        "row_count": count,
        "embed_model": os.environ.get("BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0"),
        "dims": int(os.environ.get("BEDROCK_EMBED_DIMS", "1024")),
    }


if __name__ == "__main__":
    mcp.run()
