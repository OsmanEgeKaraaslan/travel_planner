from ingestion_fixtures import entity, page

from app.ingestion.chunking import CHUNK_TOKENS, sourced_chunks
from app.ingestion.normalize import normalize


def test_every_chunk_keeps_parent_and_only_used_assertions():
    candidate = normalize(entity(), "place", "museum", {}, page())
    candidate.sources[1].claims["excerpt"] = " ".join(
        f"Sentence {i} contains fictional cultural context." for i in range(100)
    )
    chunks = sourced_chunks(candidate, lambda value: len(value.split()))
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.startswith(candidate.name + "\n")
        assert len(chunk.text.split()) <= CHUNK_TOKENS
        assert (0, "name") in chunk.references
        assert (0, "coordinates") not in chunk.references
        assert (0, "official_websites") not in chunk.references
    assert chunks[-1].references == {(0, "name"), (1, "excerpt")}
    assert all(f"Sentence {i} " in " ".join(c.text for c in chunks) for i in range(100))


def test_long_sentences_and_unicode_are_bounded_without_losing_words():
    candidate = normalize(entity(), "place", "museum", {}, page())
    candidate.sources[1].claims["excerpt"] = " ".join(f"évidence{i}" for i in range(400))
    chunks = sourced_chunks(candidate)  # Conservative UTF-8 bytes without tokenizer.
    assert all(len(c.text.encode()) <= CHUNK_TOKENS for c in chunks)
    text = " ".join(c.text for c in chunks)
    assert all(f"évidence{i}" in text for i in range(400))


def test_unsourced_parent_identity_is_rejected():
    import pytest

    candidate = normalize(entity(), "place", "museum", {}, page())
    candidate.name = "Unattributed replacement"
    with pytest.raises(ValueError, match="Parent identity"):
        sourced_chunks(candidate)
