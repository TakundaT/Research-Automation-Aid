"""PDF text extraction that keeps track of which page every character came from."""

from __future__ import annotations

import io
import re

from pypdf import PdfReader

_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")
_SPACES = re.compile(r"[ \t ]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def clean_page_text(text: str) -> str:
    text = text.replace("\r", "\n")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)  # re-join words hyphenated across lines
    text = _SPACES.sub(" ", text)
    text = _BLANK_LINES.sub("\n\n", text)
    return text.strip()


def extract_pages(pdf_bytes: bytes) -> list[str]:
    """Return the cleaned text of each page; index 0 is page 1."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page in reader.pages:
        try:
            raw = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - a single malformed page shouldn't sink the paper
            raw = ""
        pages.append(clean_page_text(raw))
    return pages


def guess_title(pages: list[str], fallback: str) -> str:
    if not pages:
        return fallback
    for line in pages[0].splitlines():
        line = line.strip()
        if 15 <= len(line) <= 200 and not line.lower().startswith(("arxiv", "http", "doi", "journal")):
            return line
    return fallback
