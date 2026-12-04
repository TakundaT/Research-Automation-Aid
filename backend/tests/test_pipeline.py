"""End-to-end tests of ingest and extraction with Bedrock, S3, SQS and the DB faked."""

import io
import json

import pytest
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from raa import bedrock, db, extraction
from raa.handlers import extract as extract_handler
from raa.handlers import ingest as ingest_handler
from raa.pdf import extract_pages

PAPER_ID = "11111111-2222-3333-4444-555555555555"

PAGE_TEXT = [
    ["Minimum Wages and Teen Employment: Evidence from Border Counties",
     "We study the effect of minimum wage increases on teen employment."],
    ["Our identification relies on a difference-in-differences design",
     "comparing contiguous county pairs that straddle state borders."],
    ["The key identifying assumption is that treated and control counties",
     "would have followed parallel trends absent the policy."],
]


def make_pdf() -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    for lines in PAGE_TEXT:
        y = 700
        for line in lines:
            c.drawString(72, y, line)
            y -= 20
        c.showPage()
    c.save()
    return buf.getvalue()


class FakeDB:
    def __init__(self):
        self.papers, self.pages, self.chunks = {}, {}, {}

    def install(self, monkeypatch):
        for name in ["create_paper", "set_status", "get_paper", "insert_pages", "get_pages",
                     "delete_chunks", "insert_chunks", "search_chunks", "save_extraction", "execute"]:
            monkeypatch.setattr(db, name, getattr(self, name))

    def create_paper(self, pid, title, key):
        self.papers[pid] = {"id": pid, "title": title, "s3_key": key, "status": "uploading"}

    def set_status(self, pid, status, error=None, num_pages=None):
        self.papers[pid].update(status=status, error=error)

    def get_paper(self, pid):
        return self.papers.get(pid)

    def insert_pages(self, pid, pages):
        self.pages[pid] = {i + 1: t for i, t in enumerate(pages)}

    def get_pages(self, pid):
        return self.pages[pid]

    def delete_chunks(self, pid):
        self.chunks[pid] = []

    def insert_chunks(self, pid, chunks):
        self.chunks[pid] = chunks

    def search_chunks(self, pid, emb, k):
        return self.chunks[pid][:k]

    def save_extraction(self, pid, ex):
        self.papers[pid].update(status="complete", extraction=ex)

    def execute(self, sql, params=None):
        if sql.startswith("UPDATE papers SET title"):
            self.papers[params["id"]]["title"] = params["t"]
        return []


class FakeS3:
    def __init__(self, data):
        self.data = data

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.data)}


class FakeSQS:
    def __init__(self):
        self.sent = []

    def send_message(self, QueueUrl, MessageBody):
        self.sent.append(json.loads(MessageBody))


MODEL_RESPONSE = {
    "fields": {
        "research_question": {"summary": "Effect of minimum wages on teen jobs.", "claims": [
            {"text": "Studies minimum wage effects on teens", "quote": "effect of minimum wage increases on teen employment", "page": 1}]},
        "identification_strategy": {"summary": "Border-county DiD.", "claims": [
            {"text": "Uses DiD", "quote": "comparing contiguous county pairs that straddle state borders", "page": 1}]},
        "key_assumptions": {"summary": "Parallel trends.", "claims": [
            {"text": "Parallel trends", "quote": "would have followed parallel trends absent the policy", "page": 3},
            {"text": "Invented", "quote": "the instrument satisfies the exclusion restriction by construction", "page": 2}]},
    }
}


@pytest.fixture
def env(monkeypatch):
    fake_db = FakeDB()
    fake_db.install(monkeypatch)
    sqs = FakeSQS()
    monkeypatch.setattr(ingest_handler, "_s3", FakeS3(make_pdf()))
    monkeypatch.setattr(ingest_handler, "_sqs", sqs)
    monkeypatch.setattr(bedrock, "embed", lambda text: [0.1] * 1024)
    monkeypatch.setattr(bedrock, "embed_many", lambda texts, workers=4: [[0.1] * 1024 for _ in texts])
    monkeypatch.setattr(bedrock, "converse", lambda system, user, max_tokens=4096: "Here you go:\n" + json.dumps(MODEL_RESPONSE))
    return fake_db, sqs


def test_pdf_pages_extracted():
    pages = extract_pages(make_pdf())
    assert len(pages) == 3
    assert "parallel trends" in pages[2]


def test_ingest_then_extract(env):
    fake_db, sqs = env
    s3_event = {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": f"papers/{PAPER_ID}.pdf"}}}]}
    out = ingest_handler.handler(
        {"Records": [{"messageId": "m1", "body": json.dumps(s3_event), "attributes": {"ApproximateReceiveCount": "1"}}]},
        None,
    )
    assert out == {"batchItemFailures": []}
    assert fake_db.papers[PAPER_ID]["status"] == "extracting"
    assert fake_db.papers[PAPER_ID]["title"].startswith("Minimum Wages")
    assert sqs.sent == [{"paper_id": PAPER_ID}]

    out = extract_handler.handler(
        {"Records": [{"messageId": "m2", "body": json.dumps(sqs.sent[0]), "attributes": {"ApproximateReceiveCount": "1"}}]},
        None,
    )
    assert out == {"batchItemFailures": []}
    paper = fake_db.papers[PAPER_ID]
    assert paper["status"] == "complete"
    fields = paper["extraction"]["fields"]
    # model cited page 1 for the DiD quote; verification corrects it to page 2
    did = fields["identification_strategy"]["claims"][0]
    assert did["page"] == 2 and did["cited_page"] == 1 and did["verified"]
    invented = fields["key_assumptions"]["claims"][1]
    assert not invented["verified"]
    assert paper["extraction"]["citation_stats"] == {"claims": 4, "verified": 3}


def test_ingest_failure_reports_partial_batch_and_marks_failed_on_last_try(env, monkeypatch):
    fake_db, _ = env
    fake_db.create_paper(PAPER_ID, "x.pdf", f"papers/{PAPER_ID}.pdf")
    monkeypatch.setattr(ingest_handler, "_s3", FakeS3(b"not a pdf"))
    s3_event = {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": f"papers/{PAPER_ID}.pdf"}}}]}

    msg = {"messageId": "m1", "body": json.dumps(s3_event), "attributes": {"ApproximateReceiveCount": "1"}}
    assert ingest_handler.handler({"Records": [msg]}, None) == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert fake_db.papers[PAPER_ID]["status"] == "processing"

    msg["attributes"]["ApproximateReceiveCount"] = "3"
    ingest_handler.handler({"Records": [msg]}, None)
    assert fake_db.papers[PAPER_ID]["status"] == "failed"


def test_parse_json_fills_missing_fields():
    out = extraction.parse_json('{"fields": {"research_question": {"summary": "s", "claims": []}}}')
    assert set(out["fields"]) == set(extraction.FIELDS)
    assert out["fields"]["key_assumptions"]["claims"] == []
