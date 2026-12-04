"""SQS-triggered: parse an uploaded PDF, chunk it, embed chunks, store in pgvector.

S3 ObjectCreated -> SQS ingest queue -> this Lambda -> SQS extract queue.
Failed messages are reported individually (partial batch response), retried by
SQS, and sent to a dead-letter queue after the max receive count.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.parse

import boto3

from .. import bedrock, db
from ..chunking import chunk_pages
from ..config import get_settings
from ..pdf import extract_pages, guess_title

log = logging.getLogger()
log.setLevel(logging.INFO)

_s3 = boto3.client("s3")
_sqs = boto3.client("sqs")

KEY_RE = re.compile(r"^papers/([0-9a-f-]{36})\.pdf$")
MAX_RECEIVES = 3  # keep in sync with the queue's maxReceiveCount in the CDK stack


def ingest(bucket: str, key: str) -> str | None:
    match = KEY_RE.match(key)
    if not match:
        log.info("ignoring object %s", key)
        return None
    paper_id = match.group(1)
    s = get_settings()

    paper = db.get_paper(paper_id)
    if paper is None:  # uploaded straight to S3 rather than through the API
        db.create_paper(paper_id, key.rsplit("/", 1)[-1], key)

    db.set_status(paper_id, "processing")
    pdf_bytes = _s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    pages = extract_pages(pdf_bytes)
    if not any(pages):
        raise ValueError("no extractable text (the PDF may be scanned images)")

    if paper is None or paper["title"].endswith(".pdf"):
        db.execute(
            "UPDATE papers SET title = :t WHERE id = CAST(:id AS uuid)",
            {"t": guess_title(pages, key), "id": paper_id},
        )

    db.insert_pages(paper_id, pages)
    chunks = chunk_pages(pages, s.chunk_chars, s.chunk_overlap)
    embeddings = bedrock.embed_many([c.content for c in chunks])
    db.delete_chunks(paper_id)
    db.insert_chunks(
        paper_id,
        [
            {
                "chunk_index": c.chunk_index,
                "page_start": c.page_start,
                "page_end": c.page_end,
                "content": c.content,
                "embedding": e,
            }
            for c, e in zip(chunks, embeddings, strict=True)
        ],
    )
    db.set_status(paper_id, "extracting", num_pages=len(pages))
    _sqs.send_message(QueueUrl=s.extract_queue_url, MessageBody=json.dumps({"paper_id": paper_id}))
    log.info("ingested %s: %d pages, %d chunks", paper_id, len(pages), len(chunks))
    return paper_id


def _s3_records(body: str) -> list[tuple[str, str]]:
    payload = json.loads(body)
    out = []
    for rec in payload.get("Records", []):  # s3:TestEvent has no Records
        bucket = rec["s3"]["bucket"]["name"]
        key = urllib.parse.unquote_plus(rec["s3"]["object"]["key"])
        out.append((bucket, key))
    return out


def handler(event: dict, context) -> dict:
    failures = []
    for message in event.get("Records", []):
        receives = int(message.get("attributes", {}).get("ApproximateReceiveCount", "1"))
        for bucket, key in _s3_records(message["body"]):
            try:
                ingest(bucket, key)
            except Exception as exc:  # noqa: BLE001
                log.exception("ingest failed for %s (receive %d)", key, receives)
                match = KEY_RE.match(key)
                if match and receives >= MAX_RECEIVES:
                    try:
                        db.set_status(match.group(1), "failed", error=f"ingest: {exc}"[:1000])
                    except Exception:  # noqa: BLE001
                        log.exception("could not record failure")
                failures.append({"itemIdentifier": message["messageId"]})
                break
    return {"batchItemFailures": failures}
