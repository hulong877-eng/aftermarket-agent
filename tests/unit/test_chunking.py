from services.knowledge.chunking import chunk_text


def test_empty():
    assert chunk_text("") == []
    assert chunk_text("   ") == []


def test_single_short_paragraph():
    assert chunk_text("你好") == ["你好"]


def test_long_text_splits():
    text = "\n\n".join("段落" + str(i) + "内容" * 60 for i in range(5))
    chunks = chunk_text(text, max_chars=200)
    assert len(chunks) > 1
    assert all(len(c) <= 300 for c in chunks)


def test_overlap_present():
    text = "\n\n".join("A" * 150 for _ in range(3))
    chunks = chunk_text(text, max_chars=200, overlap=30)
    assert len(chunks) >= 2
