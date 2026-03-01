"""Shared Amazon Bedrock utilities for bedrock-local-docs-mcp."""

import json
import os
from typing import List


def bedrock_embed(text: str, client) -> List[float]:
    """Embed a text string using Amazon Titan Text Embeddings v2 via Bedrock Runtime.

    Args:
        text: The input text to embed.
        client: A Bedrock Runtime boto3 client.

    Returns:
        A list of floats representing the embedding vector.
    """
    model_id = os.environ.get("BEDROCK_EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")
    dims = int(os.environ.get("BEDROCK_EMBED_DIMS", "1024"))

    body = json.dumps(
        {
            "inputText": text,
            "dimensions": dims,
            "normalize": True,
        }
    )

    resp = client.invoke_model(
        modelId=model_id,
        body=body,
        accept="application/json",
        contentType="application/json",
    )
    out = json.loads(resp["body"].read())
    return out["embedding"]
