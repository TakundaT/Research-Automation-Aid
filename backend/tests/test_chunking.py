from raa.chunking import chunk_pages


def test_chunks_track_page_ranges():
    pages = [("Alpha sentence. " * 80).strip(), ("Beta sentence. " * 80).strip(), "Gamma only."]
    chunks = chunk_pages(pages, max_chars=600, overlap=100)
    assert chunks[0].page_start == 1
    assert chunks[-1].page_end == 3
    for c in chunks:
        assert 1 <= c.page_start <= c.page_end <= 3
        if "Beta" in c.content and "Alpha" not in c.content:
            assert c.page_start >= 2
    # some chunk must straddle pages 1 and 2
    assert any(c.page_start == 1 and c.page_end == 2 for c in chunks)


def test_every_page_text_is_covered():
    pages = [f"Page {i} unique-token-{i}. " + "filler words here. " * 60 for i in range(1, 6)]
    chunks = chunk_pages(pages, max_chars=500, overlap=80)
    joined = " ".join(c.content for c in chunks)
    for i in range(1, 6):
        assert f"unique-token-{i}" in joined
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


def test_empty_pages_skipped():
    assert chunk_pages(["", "", ""]) == []
    chunks = chunk_pages(["", "Only page two has text."])
    assert len(chunks) == 1 and chunks[0].page_start == 2 and chunks[0].page_end == 2
