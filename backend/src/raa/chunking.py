"""Split page texts into overlapping chunks while recording each chunk's page range."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Chunk:
    chunk_index: int
    page_start: int
    page_end: int
    content: str


def chunk_pages(pages: list[str], max_chars: int = 1800, overlap: int = 250) -> list[Chunk]:
    """Chunk a document page by page.

    The text of all pages is joined, and a parallel list maps every character offset
    to its page number, so each chunk knows exactly which pages it spans. Chunk
    boundaries prefer paragraph breaks, then sentence ends, then spaces.
    """
    if overlap >= max_chars:
        raise ValueError("overlap must be smaller than max_chars")

    text_parts: list[str] = []
    page_of: list[int] = []
    for page_no, page_text in enumerate(pages, start=1):
        if not page_text:
            continue
        segment = page_text + "\n\n"
        text_parts.append(segment)
        page_of.extend([page_no] * len(segment))
    text = "".join(text_parts)

    chunks: list[Chunk] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + max_chars, n)
        if end < n:
            window = text[start:end]
            floor = int(max_chars * 0.5)
            for sep in ("\n\n", ". ", "\n", " "):
                cut = window.rfind(sep)
                if cut >= floor:
                    end = start + cut + len(sep)
                    break
        content = text[start:end].strip()
        if content:
            chunks.append(
                Chunk(
                    chunk_index=len(chunks),
                    page_start=page_of[start],
                    page_end=page_of[max(start, end - 1)],
                    content=content,
                )
            )
        if end >= n:
            break
        start = max(end - overlap, start + 1)
        # don't start a chunk mid-word
        while start < end and start > 0 and not text[start - 1].isspace():
            start += 1
    return chunks
