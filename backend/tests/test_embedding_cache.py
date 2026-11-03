import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from app.embedding_cache import EmbeddingCache
from app.execution import Deadline, ExecutionTimeout
from app.search import QueryEncoder
from app.telemetry import Telemetry

VECTOR = [1.0] + [0.0] * 383


def encoder(cache=None, telemetry=None):
    instance = object.__new__(QueryEncoder)
    calls = []
    instance.model = SimpleNamespace(encode=lambda texts: calls.append(texts) or [VECTOR.copy()])
    instance.cache = cache or EmbeddingCache()
    instance.lock = threading.Lock()
    if telemetry:
        instance.telemetry = telemetry
    return instance, calls


def test_exact_cache_hits_preserve_vectors_and_never_store_query_text():
    instance, calls = encoder()
    cold = instance.encode_query("Gothic architecture")
    warm = instance.encode_query("  Gothic   architecture ")
    assert cold == warm and len(calls) == 1
    warm[0] = 99
    assert instance.encode_query("Gothic architecture") == VECTOR
    assert "Gothic" not in repr(instance.cache.entries)
    assert all(len(key) == 64 for key in instance.cache.entries)


def test_ttl_lru_and_memory_bounds():
    clock = [1.0]
    cache = EmbeddingCache(2, 10, clock=lambda: clock[0])
    keys = [cache.key(q, "profile")[0] for q in ("Gothic", "Baroque", "Roman")]
    for key in keys[:2]:
        cache.put(key, VECTOR)
    assert cache.get(keys[0]) == VECTOR
    cache.put(keys[2], VECTOR)
    assert cache.get(keys[1]) is None  # Least recently used.
    assert cache.snapshot()["vector_bytes"] == 2 * 384 * 8
    clock[0] = 11.0
    assert cache.get(keys[0]) is None
    assert cache.snapshot()["expired"] == 1
    assert cache.snapshot()["entries"] <= 2


@pytest.mark.parametrize(
    "query",
    [
        "me@example.invalid",
        "my hotel address",
        "123 Main Street",
        "https://example.invalid",
        "passport details",
    ],
)
def test_sensitive_queries_bypass_and_do_not_evict_public_cache(query):
    instance, calls = encoder()
    instance.encode_query("Gothic architecture")
    instance.encode_query(query)
    instance.encode_query(query)
    assert len(calls) == 3 and instance.cache.snapshot()["entries"] == 1


def test_model_revision_prefix_and_model_reload_invalidate(monkeypatch):
    instance, calls = encoder()
    instance.encode_query("Gothic")
    instance.revision = "another-model-revision"
    instance.encode_query("Gothic")
    monkeypatch.setattr("app.search.QUERY_PREFIX", "different query instruction: ")
    instance.encode_query("Gothic")
    assert len(calls) == 3
    instance.model = SimpleNamespace(encode=lambda _: [[0.0, 1.0] + [0.0] * 382])
    assert instance.encode_query("Gothic")[1] == 1


def test_concurrent_identical_misses_only_encode_once():
    instance, calls = encoder()

    def encode(texts):
        calls.append(texts)
        time.sleep(0.05)
        return [VECTOR.copy()]

    instance.model.encode = encode
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(instance.encode_query, ["Gothic"] * 3))
    assert len(calls) == 1 and all(v == VECTOR for v in results)


def test_cache_hit_still_checks_cancellation_and_misses_respect_lock_deadline():
    instance, _ = encoder()
    instance.encode_query("Gothic")
    with pytest.raises(ExecutionTimeout):
        instance.encode_checked("Gothic", Deadline(0).check)
    instance.lock.acquire()
    try:
        with pytest.raises(ExecutionTimeout):
            instance.encode_checked("Baroque", Deadline(0.01).check)
        assert instance.lock.locked()
    finally:
        instance.lock.release()


def test_invalid_and_late_vectors_are_not_cached():
    instance, _ = encoder()
    instance.model.encode = lambda _: [[float("nan")] * 384]
    with pytest.raises(ValueError, match="Invalid"):
        instance.encode_query("Gothic")
    assert instance.cache.snapshot()["entries"] == 0
    deadline = Deadline(10)

    def late(_):
        deadline.until = 0
        return [VECTOR.copy()]

    instance.model.encode = late
    with pytest.raises(ExecutionTimeout):
        instance.encode_checked("Gothic", deadline.check)
    assert instance.cache.snapshot()["entries"] == 0


def test_disable_and_metadata_only_cache_telemetry():
    records = []
    telemetry = Telemetry(sink=records.append, batch=False)
    try:
        instance, calls = encoder(telemetry=telemetry)
        instance.encode_query("Gothic")
        instance.encode_query("Gothic")
        assert [r["attributes"]["cache_status"] for r in records] == ["miss", "hit"]
        assert "Gothic" not in str(records)
        instance.cache = EmbeddingCache(0)
        instance.encode_query("Gothic")
        instance.encode_query("Gothic")
        assert len(calls) == 3 and instance.cache.snapshot()["entries"] == 0
    finally:
        telemetry.close()
