"""Check every claim's supporting quote against the actual page text.

The model is asked to back each claim with a short verbatim quote and a page
number. We never trust the page number blindly:
  * exact match on the cited page            -> verified, "exact"
  * exact match on a different page          -> page corrected, "exact"
  * most word trigrams found on some page    -> verified, "approximate"
  * otherwise                                -> verified = False (shown with a warning)
"""

from __future__ import annotations

import re
import unicodedata

_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.replace("-\n", "").replace("‐", "").replace("­", "")
    return _NON_WORD.sub(" ", text).strip()


def _trigrams(words: list[str]) -> set[tuple[str, str, str]]:
    return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}


def trigram_overlap(quote: str, page: str) -> float:
    q = normalize(quote).split()
    if len(q) < 3:
        return 1.0 if " ".join(q) in normalize(page) else 0.0
    qt = _trigrams(q)
    pt = _trigrams(normalize(page).split())
    return len(qt & pt) / len(qt)


def locate_quote(
    quote: str, cited_page: int | None, pages: dict[int, str], approx_threshold: float = 0.8
) -> tuple[int | None, str]:
    """Return (page_number, match_type) where match_type is exact|approximate|none."""
    nq = normalize(quote)
    if not nq:
        return None, "none"
    norm_pages = {n: normalize(t) for n, t in pages.items()}

    if cited_page in norm_pages and nq in norm_pages[cited_page]:
        return cited_page, "exact"
    exact_hits = [n for n, t in norm_pages.items() if nq in t]
    if exact_hits:
        # prefer the hit closest to the page the model cited
        ref = cited_page or exact_hits[0]
        return min(exact_hits, key=lambda n: abs(n - ref)), "exact"

    best_page, best_score = None, 0.0
    candidates = sorted(pages, key=lambda n: (n != cited_page, abs(n - (cited_page or n))))
    for n in candidates:
        score = trigram_overlap(quote, pages[n])
        if score > best_score:
            best_page, best_score = n, score
    if best_page is not None and best_score >= approx_threshold:
        return best_page, "approximate"
    return None, "none"


def verify_extraction(extraction: dict, pages: dict[int, str]) -> dict:
    """Annotate each claim in place with page, verified and match fields."""
    total = verified = 0
    for field in extraction.get("fields", {}).values():
        for claim in field.get("claims", []):
            total += 1
            cited = claim.get("page")
            try:
                cited = int(cited) if cited is not None else None
            except (TypeError, ValueError):
                cited = None
            page, match = locate_quote(claim.get("quote", ""), cited, pages)
            claim["cited_page"] = cited
            claim["page"] = page if page is not None else cited
            claim["match"] = match
            claim["verified"] = match != "none"
            verified += claim["verified"]
    extraction["citation_stats"] = {"claims": total, "verified": verified}
    return extraction
