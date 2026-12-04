"""CloudFormation custom resource: apply schema.sql on every deploy (idempotent)."""

from __future__ import annotations

import logging
from pathlib import Path

from .. import db

log = logging.getLogger()
log.setLevel(logging.INFO)

SCHEMA = Path(__file__).resolve().parent.parent / "schema.sql"


def statements() -> list[str]:
    parts = SCHEMA.read_text().split("\n--\n")
    return [p.strip().rstrip(";") for p in parts if p.strip()]


def handler(event: dict, context) -> dict:
    request = event.get("RequestType", "Create")
    if request in ("Create", "Update"):
        for sql in statements():
            log.info("running: %s", sql.splitlines()[0])
            db.execute(sql)
    return {"PhysicalResourceId": "raa-schema"}
