"""Amazon Bedrock calls: Titan text embeddings and Claude (via the Converse API)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config

from .config import get_settings
from .retry import with_retries

_client = None


def _runtime():
    global _client
    if _client is None:
        _client = boto3.client(
            "bedrock-runtime",
            config=Config(
                read_timeout=300,
                retries={"max_attempts": 4, "mode": "adaptive"},
            ),
        )
    return _client


@with_retries(max_attempts=6)
def embed(text: str) -> list[float]:
    s = get_settings()
    body = {"inputText": text[:30000], "dimensions": s.embed_dimensions, "normalize": True}
    resp = _runtime().invoke_model(
        modelId=s.embed_model_id,
        body=json.dumps(body),
        contentType="application/json",
        accept="application/json",
    )
    return json.loads(resp["body"].read())["embedding"]


def embed_many(texts: list[str], workers: int = 4) -> list[list[float]]:
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(embed, texts))


@with_retries(max_attempts=5, base_delay=2.0, max_delay=30.0)
def converse(system: str, user: str, max_tokens: int = 4096) -> str:
    s = get_settings()
    resp = _runtime().converse(
        modelId=s.llm_model_id,
        system=[{"text": system}],
        messages=[{"role": "user", "content": [{"text": user}]}],
        inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
    )
    parts = resp["output"]["message"]["content"]
    return "".join(p.get("text", "") for p in parts)
