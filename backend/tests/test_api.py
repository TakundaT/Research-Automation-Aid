import json

import pytest

from raa import db
from raa.handlers import api


def event(method, path, headers=None, body=None, params=None):
    return {
        "rawPath": path,
        "requestContext": {"http": {"method": method}},
        "headers": headers or {},
        "body": json.dumps(body) if body else None,
        "pathParameters": params,
    }


@pytest.fixture(autouse=True)
def access_code(monkeypatch):
    monkeypatch.setattr(api, "_access_code", "s3cret")
    monkeypatch.setattr(db, "list_papers", lambda limit=100: [{"id": "a", "title": "T"}])


def test_health_needs_no_auth():
    assert api.handler(event("GET", "/health"), None)["statusCode"] == 200


def test_rejects_missing_code():
    assert api.handler(event("GET", "/papers"), None)["statusCode"] == 401


def test_rejects_wrong_code():
    assert api.handler(event("GET", "/papers", {"X-Access-Code": "nope"}), None)["statusCode"] == 401


def test_lists_with_code():
    resp = api.handler(event("GET", "/papers", {"X-Access-Code": "s3cret"}), None)
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])[0]["title"] == "T"


def test_invalid_id_is_400(monkeypatch):
    resp = api.handler(event("GET", "/papers/../../etc", {"x-access-code": "s3cret"}, params={"id": "bad"}), None)
    assert resp["statusCode"] in (400, 404)
