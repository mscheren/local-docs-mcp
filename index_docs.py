"""Document indexing pipeline for the bedrock-local-docs MCP server.

Reads documents from a directory tree, splits them into overlapping text chunks,
embeds each chunk via Amazon Bedrock, and stores the results in a local LanceDB
vector index for semantic search.
"""

import argparse
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List

import boto3
import lancedb
from botocore.exceptions import SSOTokenLoadError, TokenRetrievalError, UnauthorizedSSOTokenError
from docx import Document as DocxDocument
from lancedb.pydantic import LanceModel, Vector
from pypdf import PdfReader
from tqdm import tqdm

from bedrock import bedrock_embed


def read_text(path: Path) -> str:
    """Extract plain text from a file.

    Supports plain text formats (.txt, .md, .rst, .log, .py, .csv, .bak),
    PDF, and DOCX files. Returns an empty string for unsupported types.

    Args:
        path: Path to the file to read.

    Returns:
        Extracted text content, or an empty string if the format is unsupported.
    """
    suffix = path.suffix.lower()

    if suffix in {".txt", ".md", ".rst", ".log", ".py", ".csv", ".bak"}:
        return path.read_text(errors="ignore")

    if suffix == ".pdf":
        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)

    if suffix == ".docx":
        doc = DocxDocument(str(path))
        return "\n".join(p.text for p in doc.paragraphs)

    return ""


def chunk_text(text: str, chunk_chars: int = 1800, overlap: int = 200) -> List[str]:
    """Split text into overlapping fixed-size character chunks.

    Collapses all whitespace before splitting so chunk boundaries are clean.
    Returns an empty list for blank input.

    Args:
        text: The text to split.
        chunk_chars: Maximum number of characters per chunk.
        overlap: Number of characters to overlap between consecutive chunks.

    Returns:
        A list of text chunks.
    """
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []

    chunks = []
    i = 0
    while i < len(text):
        j = min(len(text), i + chunk_chars)
        chunks.append(text[i:j])
        if j == len(text):
            break
        i = max(0, j - overlap)
    return chunks


def iter_files(root: Path) -> Iterable[Path]:
    """Recursively yield indexable files under a root directory.

    Only files with recognised extensions are yielded:
    .txt, .md, .rst, .log, .pdf, .docx, .py, .csv, .bak.

    Args:
        root: The root directory to search.

    Yields:
        Path objects for each matching file.
    """
    exts = {".txt", ".md", ".rst", ".log", ".pdf", ".docx", ".py", ".csv", ".bak"}
    for p in root.rglob("*"):
        if p.is_file() and p.suffix.lower() in exts:
            yield p


def open_or_create_table(db, table_name: str, schema, rebuild: bool):
    """Open an existing LanceDB table or create it if absent.

    When *rebuild* is ``True`` the existing table is dropped first so it is
    recreated from scratch.

    Args:
        db: An open LanceDB connection.
        table_name: Name of the table to open or create.
        schema: LanceModel schema to use when creating the table.
        rebuild: If ``True``, drop the table before creating it.

    Returns:
        The opened or newly created LanceDB table.
    """
    if rebuild:
        try:
            db.drop_table(table_name)
        except Exception:
            pass
        return db.create_table(table_name, schema=schema, mode="overwrite")

    try:
        return db.open_table(table_name)
    except Exception:
        return db.create_table(table_name, schema=schema)


def verify_sso_token(session) -> None:
    """Validate the SSO token before any destructive index operation.

    A rebuild drops the existing table before re-indexing. If the SSO token has
    expired, the first Bedrock embedding call only fails *after* the drop, which
    leaves the index empty (the failure mode this check exists to prevent).

    Resolving the cached token here checks its expiry up front -- refreshing it
    where possible and raising otherwise -- without issuing a Bedrock request, so
    an expired token aborts the run while the existing index is still intact.
    Profiles that do not use SSO (e.g. static credentials) have no token to check
    and are skipped.

    Args:
        session: A boto3 Session configured with the target profile.

    Raises:
        SystemExit: If the SSO token has expired and cannot be refreshed.
    """
    # boto3 exposes the SSO token only through the underlying botocore session.
    token_provider = session._session.get_component("token_provider")
    token = token_provider.load_token() if token_provider else None
    if token is None:
        return

    try:
        frozen = token.get_frozen_token()
    except (TokenRetrievalError, UnauthorizedSSOTokenError, SSOTokenLoadError) as exc:
        raise SystemExit(
            "SSO token expired or unavailable; index left untouched. "
            f"Refresh it with 'aws sso login' and retry. Details: {exc}"
        ) from exc

    expiration = getattr(frozen, "expiration", None)
    if expiration is not None:
        if expiration.tzinfo is None:
            expiration = expiration.replace(tzinfo=timezone.utc)
        if expiration <= datetime.now(timezone.utc):
            raise SystemExit(
                f"SSO token expired at {expiration.isoformat()}; index left untouched. "
                "Refresh it with 'aws sso login' and retry."
            )


def main():
    """Entry point for the document indexing pipeline.

    Parses CLI arguments (or falls back to environment variables), reads all
    supported documents from ``docs_dir``, chunks and embeds them via Bedrock,
    and writes the resulting vectors into a LanceDB table at ``index_dir``.

    Environment variables:
        DOCS_DIR: Path to the directory containing source documents.
        INDEX_DIR: Path where the LanceDB index is stored.
        TABLE_NAME: Name of the LanceDB table (default: ``docs``).
        AWS_PROFILE: Optional AWS profile name.
        AWS_REGION: AWS region for the Bedrock client (required).
        BEDROCK_EMBED_MODEL_ID: Bedrock embedding model ID.
        BEDROCK_EMBED_DIMS: Embedding dimensionality (default: ``1024``).

    Raises:
        SystemExit: If neither ``DOCS_DIR``/``--docs-dir`` nor
            ``INDEX_DIR``/``--index-dir`` are provided.
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs-dir", default=os.environ.get("DOCS_DIR"))
    ap.add_argument("--index-dir", default=os.environ.get("INDEX_DIR"))
    ap.add_argument("--table-name", default=os.environ.get("TABLE_NAME", "docs"))
    ap.add_argument("--rebuild", action="store_true", help="Drop and rebuild the table")
    args = ap.parse_args()

    if not args.docs_dir or not args.index_dir:
        raise SystemExit("Set DOCS_DIR and INDEX_DIR (or pass --docs-dir / --index-dir).")

    docs_dir = Path(args.docs_dir).expanduser().resolve()
    index_dir = Path(args.index_dir).expanduser().resolve()
    index_dir.mkdir(parents=True, exist_ok=True)

    dims = int(os.environ.get("BEDROCK_EMBED_DIMS", "1024"))

    session = boto3.Session(
        profile_name=os.environ.get("AWS_PROFILE"),
        region_name=os.environ["AWS_REGION"],
    )
    client = session.client("bedrock-runtime")

    class DocChunk(LanceModel):
        """LanceDB schema for a single document chunk with its embedding vector."""

        id: str
        source_path: str
        chunk_id: int
        text: str
        vector: Vector(dims)

    db = lancedb.connect(str(index_dir))

    # On a rebuild the table is dropped before re-indexing, so confirm the SSO
    # token is valid first -- otherwise an expired token leaves an empty index.
    if args.rebuild:
        verify_sso_token(session)

    tbl = open_or_create_table(db, args.table_name, DocChunk, args.rebuild)

    if not args.rebuild:
        existing = {r["source_path"] for r in tbl.search().limit(1_000_000).to_list()}
    else:
        existing = set()

    files = list(iter_files(docs_dir))
    added_rows = 0

    for path in tqdm(files, desc="Indexing"):
        if str(path) in existing:
            continue
        raw = read_text(path)
        chunks = chunk_text(raw)
        if not chunks:
            continue

        rows: List[Dict] = []
        for i, chunk in enumerate(chunks):
            if len(chunk) < 80:
                continue
            vec = bedrock_embed(chunk, client)
            rows.append(
                {
                    "id": str(uuid.uuid4()),
                    "source_path": str(path),
                    "chunk_id": i,
                    "text": chunk,
                    "vector": vec,
                }
            )

        if rows:
            tbl.add(rows)
            added_rows += len(rows)

    print(f"Indexed {len(files)} files; added {added_rows} chunks.")
    print(f"Local DB: {index_dir}")
    print(f"Table: {args.table_name}")


if __name__ == "__main__":
    main()
