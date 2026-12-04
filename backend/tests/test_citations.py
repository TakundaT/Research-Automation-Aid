from raa.citations import locate_quote, verify_extraction

PAGES = {
    1: "We study the effect of minimum wage increases on teen employment in the United States.",
    2: "Our identification relies on a difference-in-differences design comparing contiguous\ncounty pairs that straddle state borders.",
    3: "The key identifying assumption is that, absent the policy, employment in treated and control "
       "counties would have followed parallel trends.",
}


def test_exact_match_on_cited_page():
    assert locate_quote("comparing contiguous county pairs", 2, PAGES) == (2, "exact")


def test_wrong_page_is_corrected():
    assert locate_quote("would have followed parallel trends", 1, PAGES) == (3, "exact")


def test_normalization_handles_case_punctuation_and_line_breaks():
    page, match = locate_quote("Difference in differences design comparing contiguous county pairs", 2, PAGES)
    assert (page, match) == (2, "exact")


def test_approximate_match():
    quote = "The key identifying assumption is that absent the policy employment in treated and control counties followed parallel trends"
    page, match = locate_quote(quote, 3, PAGES)
    assert page == 3 and match == "approximate"


def test_fabricated_quote_is_rejected():
    assert locate_quote("we use a regression discontinuity at the age 65 threshold", 2, PAGES) == (None, "none")


def test_verify_extraction_annotates_claims():
    ex = {
        "fields": {
            "research_question": {"claims": [{"text": "x", "quote": "effect of minimum wage increases", "page": 1}]},
            "key_assumptions": {"claims": [{"text": "y", "quote": "made up sentence about instruments", "page": "3"}]},
        }
    }
    out = verify_extraction(ex, PAGES)
    rq = out["fields"]["research_question"]["claims"][0]
    ka = out["fields"]["key_assumptions"]["claims"][0]
    assert rq["verified"] and rq["page"] == 1
    assert not ka["verified"] and ka["page"] == 3
    assert out["citation_stats"] == {"claims": 2, "verified": 1}
