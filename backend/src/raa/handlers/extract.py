"""SQS-triggered: run the RAG extraction for one paper and store the cited result."""

from __future__ import annotations

import json
import logging

from .. import db
from ..config import get_settings
from ..extraction import extract_paper

log = logging.getLogger()
log.setLevel(logging.INFO)

MAX_RECEIVES = 3  # keep in sync with the queue's maxReceiveCount in the CDK stack


def handler(event: dict, context) -> dict:
    failures = []
    for message in event.get("Records", []):
        receives = int(message.get("attributes", {}).get("ApproximateReceiveCount", "1"))
        paper_id = json.loads(message["body"])["paper_id"]
        try:
            result = extract_paper(paper_id, get_settings().top_k)
            db.save_extraction(paper_id, result)
            log.info("extracted %s: %s", paper_id, result.get("citation_stats"))
        except Exception as exc:  # noqa: BLE001
            log.exception("extraction failed for %s (receive %d)", paper_id, receives)
            if receives >= MAX_RECEIVES:
                try:
                    db.set_status(paper_id, "failed", error=f"extract: {exc}"[:1000])
                except Exception:  # noqa: BLE001
                    log.exception("could not record failure")
            failures.append({"itemIdentifier": message["messageId"]})
    return {"batchItemFailures": failures}
