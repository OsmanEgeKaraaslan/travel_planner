"""Process-local exact embedding cache: bounded LRU/TTL, no raw query storage."""

import hashlib
import hmac
import math
import re
import secrets
import threading
import time
from array import array
from collections import OrderedDict
from collections.abc import Callable

# Deliberately conservative. This is a cache eligibility rule, not a PII detector.
SENSITIVE = re.compile(
    r"@|https?://|\b\d|\b(?:home|hotel|address|passport|password|secret|token|email|phone)\b",
    re.IGNORECASE,
)


class EmbeddingCache:
    def __init__(
        self,
        capacity: int = 256,
        ttl_seconds: int = 600,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not 0 <= capacity <= 1024 or not 1 <= ttl_seconds <= 3600:
            raise ValueError("Embedding cache bounds exceeded")
        self.capacity, self.ttl, self.clock = capacity, ttl_seconds, clock
        self.secret = secrets.token_bytes(32)
        self.lock = threading.Lock()
        self.entries: OrderedDict[str, tuple[float, array[float]]] = OrderedDict()
        self.hits = self.misses = self.evictions = self.expired = self.bypasses = 0

    def key(self, query: str, namespace: str) -> tuple[str | None, str]:
        if not self.capacity:
            return None, "disabled"
        normalized = " ".join(query.split())  # Case and punctuation remain meaningful.
        if len(normalized) > 240 or SENSITIVE.search(normalized):
            with self.lock:
                self.bypasses += 1
            return None, "bypass"
        value = namespace + "\0" + normalized
        return hmac.new(self.secret, value.encode(), hashlib.sha256).hexdigest(), "miss"

    def get(self, key: str | None) -> list[float] | None:
        if key is None:
            return None
        with self.lock:
            found = self.entries.get(key)
            if found is None:
                self.misses += 1
                return None
            expires, vector = found
            if self.clock() >= expires:
                del self.entries[key]
                self.expired += 1
                self.misses += 1
                return None
            self.entries.move_to_end(key)
            self.hits += 1
            return list(vector)  # Callers cannot mutate the cached vector.

    def put(self, key: str | None, vector: list[float]) -> None:
        if key is None:
            return
        if (
            len(vector) != 384
            or not all(math.isfinite(v) for v in vector)
            or (abs(sum(v * v for v in vector) - 1) >= 0.002)
        ):
            raise ValueError("Invalid cached embedding")
        with self.lock:
            now = self.clock()
            for old, (expires, _) in list(self.entries.items()):
                if now >= expires:
                    del self.entries[old]
                    self.expired += 1
            self.entries[key] = (now + self.ttl, array("d", vector))
            self.entries.move_to_end(key)
            while len(self.entries) > self.capacity:
                self.entries.popitem(last=False)
                self.evictions += 1

    def snapshot(self) -> dict[str, int]:
        with self.lock:
            return dict(
                entries=len(self.entries),
                hits=self.hits,
                misses=self.misses,
                evictions=self.evictions,
                expired=self.expired,
                bypasses=self.bypasses,
                vector_bytes=len(self.entries) * 384 * 8,
            )
