"""Thin wrapper around the RDS Data API (Aurora Serverless v2 PostgreSQL + pgvector).

Using the Data API means the Lambdas don't need to run inside the VPC, so no NAT
gateway is required to reach Bedrock, and there is no connection pool to manage.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from typing import Any

import boto3
from botocore.config import Config

from .config import get_settings
from .retry import with_retries

_client = None


def _rds():
    global _client
    if _client is None:
        _client = boto3.client(
            "rds-data", config=Config(retries={"max_attempts": 3, "mode": "standard"})
        )
    return _client


def _param(name: str, value: Any) -> dict:
    if value is None:
        return {"name": name, "value": {"isNull": True}}
    if isinstance(value, bool):
        return {"name": name, "value": {"booleanValue": value}}
    if isinstance(value, int):
        return {"name": name, "value": {"longValue": value}}
    if isinstance(value, float):
        return {"name": name, "value": {"doubleValue": value}}
    if isinstance(value, (dict, list)):
        return {"name": name, "value": {"stringValue": json.dumps(value)}, "typeHint": "JSON"}
    return {"name": name, "value": {"stringValue": str(value)}}


def _params(params: dict | None) -> list[dict]:
    return [_param(k, v) for k, v in (params or {}).items()]


def vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


@with_retries(max_attempts=6, base_delay=1.0, max_delay=15.0)
def execute(sql: str, params: dict | None = None) -> list[dict]:
    """Run one statement and return rows as dicts (via formatRecordsAs=JSON)."""
    s = get_settings()
    resp = _rds().execute_statement(
        resourceArn=s.db_cluster_arn,
        secretArn=s.db_secret_arn,
        database=s.db_name,
        sql=sql,
        parameters=_params(params),
        formatRecordsAs="JSON",
    )
    records = resp.get("formattedRecords")
    return json.loads(records) if records else []


@with_retries(max_attempts=6, base_delay=1.0, max_delay=15.0)
def batch_execute(sql: str, param_sets: Iterable[dict]) -> None:
    s = get_settings()
    sets = [_params(p) for p in param_sets]
    # Data API caps request size; keep batches modest.
    for i in range(0, len(sets), 50):
        _rds().batch_execute_statement(
            resourceArn=s.db_cluster_arn,
            secretArn=s.db_secret_arn,
            database=s.db_name,
            sql=sql,
            parameterSets=sets[i : i + 50],
        )


# ---------- queries ----------

def create_paper(paper_id: str, title: str, s3_key: str) -> None:
    execute(
        "INSERT INTO papers (id, title, s3_key, status) VALUES (CAST(:id AS uuid), :title, :key, 'uploading')",
        {"id": paper_id, "title": title, "key": s3_key},
    )


def set_status(paper_id: str, status: str, error: str | None = None, num_pages: int | None = None) -> None:
    execute(
        """UPDATE papers SET status = :status, error = :error,
               num_pages = COALESCE(:pages, num_pages), updated_at = now()
           WHERE id = CAST(:id AS uuid)""",
        {"id": paper_id, "status": status, "error": error, "pages": num_pages},
    )


def get_paper(paper_id: str) -> dict | None:
    rows = execute(
        """SELECT id::text, title, s3_key, status, error, num_pages,
                  extraction::text AS extraction, created_at::text, updated_at::text
           FROM papers WHERE id = CAST(:id AS uuid)""",
        {"id": paper_id},
    )
    if not rows:
        return None
    row = rows[0]
    row["extraction"] = json.loads(row["extraction"]) if row.get("extraction") else None
    return row


def list_papers(limit: int = 100) -> list[dict]:
    return execute(
        """SELECT id::text, title, status, num_pages, created_at::text, updated_at::text
           FROM papers ORDER BY created_at DESC LIMIT :limit""",
        {"limit": limit},
    )


def delete_chunks(paper_id: str) -> None:
    execute("DELETE FROM chunks WHERE paper_id = CAST(:id AS uuid)", {"id": paper_id})


def insert_chunks(paper_id: str, chunks: list[dict]) -> None:
    batch_execute(
        """INSERT INTO chunks (paper_id, chunk_index, page_start, page_end, content, embedding)
           VALUES (CAST(:paper_id AS uuid), :idx, :ps, :pe, :content, CAST(:emb AS vector))""",
        [
            {
                "paper_id": paper_id,
                "idx": c["chunk_index"],
                "ps": c["page_start"],
                "pe": c["page_end"],
                "content": c["content"],
                "emb": vector_literal(c["embedding"]),
            }
            for c in chunks
        ],
    )


def insert_pages(paper_id: str, pages: list[str]) -> None:
    execute("DELETE FROM pages WHERE paper_id = CAST(:id AS uuid)", {"id": paper_id})
    batch_execute(
        "INSERT INTO pages (paper_id, page_number, content) VALUES (CAST(:paper_id AS uuid), :n, :content)",
        [{"paper_id": paper_id, "n": i + 1, "content": text} for i, text in enumerate(pages)],
    )


def get_pages(paper_id: str) -> dict[int, str]:
    rows = execute(
        "SELECT page_number, content FROM pages WHERE paper_id = CAST(:id AS uuid) ORDER BY page_number",
        {"id": paper_id},
    )
    return {r["page_number"]: r["content"] for r in rows}


def search_chunks(paper_id: str, query_embedding: Sequence[float], k: int) -> list[dict]:
    return execute(
        """SELECT id, chunk_index, page_start, page_end, content,
                  1 - (embedding <=> CAST(:emb AS vector)) AS score
           FROM chunks WHERE paper_id = CAST(:id AS uuid)
           ORDER BY embedding <=> CAST(:emb AS vector) LIMIT :k""",
        {"id": paper_id, "emb": vector_literal(query_embedding), "k": k},
    )


def save_extraction(paper_id: str, extraction: dict) -> None:
    execute(
        """UPDATE papers SET extraction = CAST(:ex AS jsonb), status = 'complete', error = NULL,
               updated_at = now() WHERE id = CAST(:id AS uuid)""",
        {"id": paper_id, "ex": json.dumps(extraction)},
    )
