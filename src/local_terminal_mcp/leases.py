"""Advisory reservations, shared only by clients of one server."""

import secrets
import threading
import time

from .policy import PolicyError


class Leases:
    def __init__(self):
        self.lock = threading.Lock()
        self.entries = {}

    def handle(self, op, name, token, seconds):
        with self.lock:
            now = time.monotonic()
            self.entries = {k: v for k, v in self.entries.items() if v[1] > now}
            if op == "leases":
                return {
                    "resources": {
                        k: round(v[1] - now, 2) for k, v in self.entries.items()
                    }
                }
            if not name or len(name) > 100:
                raise PolicyError("resource name required (1–100 characters)")
            item = self.entries.get(name)
            if item and not secrets.compare_digest(item[0].encode(), token.encode()):
                raise PolicyError("already reserved")
            if op == "release":
                if not item:
                    raise PolicyError("unknown reservation")
                del self.entries[name]
                return {"released": True}
            if len(self.entries) >= 100 and not item:
                raise PolicyError("lease capacity reached")
            key = item[0] if item else secrets.token_hex(16)
            self.entries[name] = (key, now + seconds)
            return {"resource": name, "token": key, "seconds": seconds}
