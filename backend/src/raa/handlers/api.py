"""HTTP API (API Gateway v2) handler for the React frontend."""

from __future__ import annotations

import hmac
import json
import logging
import re
import uuid

import boto3
from botocore.config import Config

from .. import db
from ..config import get_settings

log = logging.getLogger()
log.setLevel(logging.INFO)

_s3 = boto3.client("s3", config=Config(signature_version="s3v4"))
_sqs = boto3.client("sqs")
_secrets = boto3.client("secretsmanager")
_access_code: str | None = None

UUID_RE = re.compile(r"^[0-9a-f-]{36}$")
MAX_UPLOAD_BYTES = 40 * 1024 * 1024


def _response(status: int, body: dict | list) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, default=str),
    }


def _expected_code() -> str:
    global _access_code
    if _access_code is None:
        arn = get_settings().access_secret_arn
        _access_code = _secrets.get_secret_value(SecretId=arn)["SecretString"] if arn else ""
    return _access_code


def _authorized(event: dict) -> bool:
    expected = _expected_code()
    if not expected:
        return True
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    return hmac.compare_digest(headers.get("x-access-code", ""), expected)


def _body(event: dict) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        import base64

        raw = base64.b64decode(raw).decode()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def create_paper(event: dict) -> dict:
    body = _body(event)
    filename = str(body.get("filename") or "paper.pdf")[:200]
    title = str(body.get("title") or filename.rsplit(".", 1)[0])[:300]
    paper_id = str(uuid.uuid4())
    key = f"papers/{paper_id}.pdf"
    db.create_paper(paper_id, title, key)
    upload = _s3.generate_presigned_post(
        Bucket=get_settings().bucket,
        Key=key,
        Fields={"Content-Type": "application/pdf"},
        Conditions=[
            {"Content-Type": "application/pdf"},
            ["content-length-range", 1, MAX_UPLOAD_BYTES],
        ],
        ExpiresIn=900,
    )
    return _response(201, {"id": paper_id, "upload": upload})


def get_paper(paper_id: str) -> dict:
    if not UUID_RE.match(paper_id):
        return _response(400, {"error": "invalid id"})
    paper = db.get_paper(paper_id)
    if not paper:
        return _response(404, {"error": "not found"})
    paper["pdf_url"] = _s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": get_settings().bucket, "Key": paper["s3_key"]},
        ExpiresIn=3600,
    )
    return _response(200, paper)


def reprocess(paper_id: str) -> dict:
    if not UUID_RE.match(paper_id) or not db.get_paper(paper_id):
        return _response(404, {"error": "not found"})
    db.set_status(paper_id, "extracting")
    _sqs.send_message(QueueUrl=get_settings().extract_queue_url, MessageBody=json.dumps({"paper_id": paper_id}))
    return _response(202, {"id": paper_id, "status": "extracting"})


def handler(event: dict, context) -> dict:
    method = event.get("requestContext", {}).get("http", {}).get("method", "GET")
    path = event.get("rawPath", "/")
    params = event.get("pathParameters") or {}

    if path == "/health":
        return _response(200, {"ok": True})
    if method == "OPTIONS":
        return _response(204, {})
    if not _authorized(event):
        return _response(401, {"error": "missing or wrong access code"})

    try:
        if method == "GET" and path == "/papers":
            return _response(200, db.list_papers())
        if method == "POST" and path == "/papers":
            return create_paper(event)
        if method == "GET" and "id" in params and path.count("/") == 2:
            return get_paper(params["id"])
        if method == "POST" and "id" in params and path.endswith("/reprocess"):
            return reprocess(params["id"])
    except Exception:  # noqa: BLE001
        log.exception("request failed")
        return _response(500, {"error": "internal error"})
    return _response(404, {"error": "route not found"})
