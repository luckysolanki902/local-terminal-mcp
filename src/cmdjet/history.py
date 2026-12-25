"""Optional per-project history. Never store raw commands or entire logs."""

import hashlib
import json
import os
import sqlite3
import threading
from contextlib import closing
from pathlib import Path

from .output import diagnostics
from .policy import PolicyError


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def revision(root):
    """Read local Git metadata without invoking project hooks."""
    base = root / ".git"
    try:

        def read(path):
            if not path.resolve().is_relative_to(root) or not path.is_file():
                return ""
            with path.open("rb") as f:
                return f.read(256).decode("ascii").strip()

        head = read(base / "HEAD")
        if head.startswith("ref: refs/"):
            head = read(base / head[5:])
        if len(head) in (40, 64) and all(ch in "abcdef0123456789" for ch in head):
            return head
    except (OSError, UnicodeError):
        pass
    return None


class History:
    def __init__(self, root, directory, *, excerpts=False):
        self.excerpts = excerpts
        self.root = root
        self.lock = threading.Lock()
        directory = Path(directory).expanduser().resolve()
        if directory.is_relative_to(root):
            raise PolicyError("history must be outside project")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name == "posix" and directory.stat().st_mode & 0o077:
            raise PolicyError("use a private history directory (mode 0700)")
        scope = str(root) + ("-excerpts" if excerpts else "-fingerprints")
        self.path = directory / (digest(scope) + ".sqlite")
        if self.path.is_symlink():
            raise PolicyError("invalid history path")
        flags = os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags, 0o600)
        try:
            if os.name == "posix" and os.fstat(fd).st_mode & 0o077:
                raise PolicyError("history database must be private")
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, "
                "signature TEXT, ended REAL, payload TEXT)"
            )

    def save(self, job):
        text, shown, total = job.output_tail(0)
        findings = list(diagnostics(text))
        record = dict(
            id=job.id,
            status=job.status,
            exit=job.returncode,
            ended=job.ended_at,
            revision=job.revision,
            signature=digest(job.cwd + "\0" + job.command),
            failures=[x[:240] if self.excerpts else digest(x) for x in findings[:100]],
            incomplete=job.incomplete
            or shown < total
            or len(findings) > 100
            or (self.excerpts and any(len(x) > 240 for x in findings)),
        )
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO runs VALUES(?,?,?,?)",
                (job.id, record["signature"], job.ended_at, json.dumps(record)),
            )
            db.execute(
                "DELETE FROM runs WHERE id NOT IN "
                "(SELECT id FROM runs ORDER BY ended DESC LIMIT 100)"
            )

    def recent(self, query=""):
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT payload FROM runs ORDER BY ended DESC")
            return [
                json.loads(row[0]) for row in rows if query.lower() in row[0].lower()
            ][:10]

    def compare(self, current, baseline):
        with closing(sqlite3.connect(self.path)) as db:

            def fetch(key):
                row = db.execute(
                    "SELECT payload FROM runs WHERE id=?", (key,)
                ).fetchone()
                if not row:
                    raise PolicyError("history record unavailable")
                return json.loads(row[0])

            a, b = fetch(current), fetch(baseline)
        if (
            a["signature"] != b["signature"]
            or a["incomplete"]
            or b["incomplete"]
            or any(
                x["status"] not in ("succeeded", "failed")
                or (x["status"] == "failed" and not x["failures"])
                for x in (a, b)
            )
        ):
            raise PolicyError("need matching commands and complete, classified results")
        left, right = set(a["failures"]), set(b["failures"])
        return dict(
            new=sorted(left - right),
            existing=sorted(left & right),
            resolved=sorted(right - left),
        )
