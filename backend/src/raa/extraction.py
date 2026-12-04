"""Retrieval-augmented extraction of a paper's research design."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from . import bedrock, db
from .citations import verify_extraction
from .retry import RetryableError, with_retries

FIELDS: dict[str, dict[str, str]] = {
    "research_question": {
        "label": "Research question",
        "query": "research question, main objective, what this paper asks, we study, we estimate the effect of",
        "instruction": "The causal or descriptive question the paper answers, including the outcome, the treatment or variable of interest, and the population or setting.",
    },
    "identification_strategy": {
        "label": "Identification strategy",
        "query": "identification strategy, empirical strategy, instrumental variable, difference-in-differences, regression discontinuity, natural experiment, exogenous variation, fixed effects",
        "instruction": "How the paper isolates the effect: the research design (e.g. IV, DiD, RD, RCT, structural model), the source of variation, the estimating equation, and the data used.",
    },
    "key_assumptions": {
        "label": "Key assumptions",
        "query": "identifying assumption, parallel trends, exclusion restriction, exogeneity, monotonicity, no manipulation, robustness, threats to validity",
        "instruction": "The assumptions the identification relies on (e.g. parallel trends, exclusion restriction, continuity at the cutoff) and how the paper tests or defends them.",
    },
}

SYSTEM_PROMPT = """You are a careful research assistant for empirical economists.
You read excerpts from one paper and extract its research design.

Rules:
- Use ONLY the excerpts provided. Never rely on outside knowledge of the paper.
- Every claim must be supported by a short VERBATIM quote (8 to 40 words) copied exactly from one excerpt, plus the page number where that quote appears.
- Each excerpt header shows its page range. If an excerpt spans two pages, give the page where the quote actually appears as best you can tell.
- If the excerpts do not establish something, say so in the summary and return fewer claims. Do not guess.
- Respond with a single JSON object and nothing else."""

OUTPUT_SPEC = """Return JSON with exactly this shape:
{
  "fields": {
    "<field_key>": {
      "summary": "2-4 sentence plain-language summary",
      "claims": [
        {"text": "one specific claim", "quote": "verbatim supporting quote", "page": 7}
      ]
    }
  }
}
Field keys and what each should contain:
"""


def build_context(paper_id: str, top_k: int, embed: Callable[[str], list[float]] | None = None) -> list[dict]:
    """Retrieve the most relevant chunks for every field and merge them."""
    embed = embed or bedrock.embed
    selected: dict[int, dict] = {}
    for spec in FIELDS.values():
        for row in db.search_chunks(paper_id, embed(spec["query"]), top_k):
            selected.setdefault(row["chunk_index"], row)
    return [selected[i] for i in sorted(selected)]


def format_context(chunks: list[dict]) -> str:
    blocks = []
    for c in chunks:
        pages = f"page {c['page_start']}" if c["page_start"] == c["page_end"] else f"pages {c['page_start']}-{c['page_end']}"
        blocks.append(f"[Excerpt {c['chunk_index']} | {pages}]\n{c['content']}")
    return "\n\n---\n\n".join(blocks)


def build_user_prompt(context: str) -> str:
    field_lines = "\n".join(f'- "{k}": {v["instruction"]}' for k, v in FIELDS.items())
    return f"<excerpts>\n{context}\n</excerpts>\n\n{OUTPUT_SPEC}{field_lines}"


_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def parse_json(text: str) -> dict:
    match = _JSON_BLOCK.search(text)
    if not match:
        raise ValueError("model response contained no JSON object")
    data = json.loads(match.group(0))
    if "fields" not in data or not isinstance(data["fields"], dict):
        raise ValueError("model response missing 'fields'")
    for key in FIELDS:
        data["fields"].setdefault(key, {"summary": "Not found in the retrieved excerpts.", "claims": []})
        data["fields"][key].setdefault("claims", [])
        data["fields"][key]["label"] = FIELDS[key]["label"]
    # drop any keys we didn't ask for
    data["fields"] = {k: data["fields"][k] for k in FIELDS}
    return data


@with_retries(max_attempts=3, base_delay=1.0)
def _ask_model(user_prompt: str) -> dict:
    raw = bedrock.converse(SYSTEM_PROMPT, user_prompt)
    try:
        return parse_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        raise RetryableError(f"unparseable model output: {exc}") from exc


def extract_paper(paper_id: str, top_k: int) -> dict:
    chunks = build_context(paper_id, top_k)
    if not chunks:
        raise ValueError("no text chunks found for paper (is it a scanned PDF?)")
    result = _ask_model(build_user_prompt(format_context(chunks)))
    result = verify_extraction(result, db.get_pages(paper_id))
    result["retrieved_chunks"] = [
        {"chunk_index": c["chunk_index"], "page_start": c["page_start"], "page_end": c["page_end"]}
        for c in chunks
    ]
    return result
