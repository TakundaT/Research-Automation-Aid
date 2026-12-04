"""Runtime configuration, read from environment variables set by the CDK stack."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    bucket: str
    db_cluster_arn: str
    db_secret_arn: str
    db_name: str
    extract_queue_url: str
    access_secret_arn: str
    llm_model_id: str
    embed_model_id: str
    embed_dimensions: int
    chunk_chars: int
    chunk_overlap: int
    top_k: int


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    env = os.environ
    return Settings(
        bucket=env.get("PAPERS_BUCKET", ""),
        db_cluster_arn=env.get("DB_CLUSTER_ARN", ""),
        db_secret_arn=env.get("DB_SECRET_ARN", ""),
        db_name=env.get("DB_NAME", "raa"),
        extract_queue_url=env.get("EXTRACT_QUEUE_URL", ""),
        access_secret_arn=env.get("ACCESS_SECRET_ARN", ""),
        llm_model_id=env.get("LLM_MODEL_ID", "us.anthropic.claude-sonnet-4-20250514-v1:0"),
        embed_model_id=env.get("EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0"),
        embed_dimensions=int(env.get("EMBED_DIMENSIONS", "1024")),
        chunk_chars=int(env.get("CHUNK_CHARS", "1800")),
        chunk_overlap=int(env.get("CHUNK_OVERLAP", "250")),
        top_k=int(env.get("TOP_K", "8")),
    )
