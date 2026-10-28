"""Small bounded single-worker admission control for public read-only search."""

import hashlib
import hmac
import threading
import time
from collections import OrderedDict, deque


class SearchAdmission:
    def __init__(self, secret: str, per_minute: int = 30):
        self.secret, self.per_minute = secret.encode(), per_minute
        self.clients: OrderedDict[str, deque[float]] = OrderedDict()
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(2)

    def admit(self, address: str) -> bool:
        key = hmac.new(self.secret, address.encode(), hashlib.sha256).hexdigest()
        now = time.monotonic()
        with self.lock:
            queue = self.clients.setdefault(key, deque())
            self.clients.move_to_end(key)
            while queue and queue[0] <= now - 60:
                queue.popleft()
            if len(queue) >= self.per_minute:
                return False
            queue.append(now)
            while len(self.clients) > 1024:
                self.clients.popitem(last=False)
        return True
