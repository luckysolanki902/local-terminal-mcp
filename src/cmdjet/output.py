"""Cursor reads over a bounded byte stream. Cursors belong to callers."""

import codecs
import re
import time

from .policy import PolicyError

_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_SECRET = re.compile(
    r"(?i)\b(password|passwd|api[_-]?key|secret|token|authorization)([\s:=]+)(?:bearer\s+)?[^\s,;]+"
)
_MARKER = re.compile(
    r"(?i)(?:\b(?:error\w*|fail(?:ed|ure|ures)?|panic|exception|"
    r"warning|fatal)\b|^FAIL\s|^E\s+|^✗|^×|^--- FAIL:)"
)
_SUMMARY = re.compile(
    r"(?i)\b(passed|succeeded|completed|finished|skipped|tests?:|success|"
    r"ready|done)\b|^ok\s|^test result:"
)


_FIELD = re.compile(
    rb"""(?i)(?:password|passwd|api[_-]?key|secret|token|authorization|bearer"""
    rb"""|cookie|access[_-]?key|private[_-]?key)["']?[\s:=]"""
)


class CaptureFilter:
    """Mask credential fields before storage without changing cursor offsets."""

    def __init__(self):
        self.prefix = b""
        self.hidden = False

    def feed(self, data: bytes) -> bytes:
        parts = data.split(b"\n")
        for index, part in enumerate(parts):
            if index:
                self.prefix = b""
                self.hidden = False
            if self.hidden:
                parts[index] = b"*" * len(part)
                continue
            combined = self.prefix + part
            field = _FIELD.search(combined)
            if field:
                start = max(0, field.end() - len(self.prefix))
                parts[index] = part[:start] + b"*" * (len(part) - start)
                self.hidden = True
                self.prefix = b""
            else:
                self.prefix = combined[-32:]
        return b"\n".join(parts)


def scrub(text):
    text = _ANSI.sub("", text)
    text = _SECRET.sub(lambda m: m[1] + m[2] + "[redacted]", text)
    return re.sub(r"(?i)\bbearer\s+[^\s,;]+", "Bearer [redacted]", text)


def diagnostics(text):
    """Group exact diagnostics and keep a stable identity where possible."""
    found = {}
    for line in text.splitlines():
        line = scrub(line).strip()
        if not line or not _MARKER.search(line):
            continue
        if re.search(
            r"\b0 (?:errors?|failed|failures?|warnings?)\b", line, re.I
        ) and not _MARKER.search(
            re.sub(
                r"\b0 (?:errors?|failed|failures?|warnings?)\b", "", line, flags=re.I
            )
        ):
            continue
        if (
            re.fullmatch(r"[=\s\d.,a-z]+", line)
            and " failed" in line
            and " in " in line
        ):
            continue
        key = (
            line.split(" - ", 1)[0] if line.startswith(("FAILED ", "ERROR ")) else line
        )
        found[key] = found.get(key, 0) + 1
    return found


def summarize(text):
    lines = text.splitlines()
    findings = diagnostics(text)
    # Keep compiler locations and tool-specific summaries without flooding
    # the caller with individual successful test rows.
    extra = re.compile(
        r"^(?:Tests:|Test Suites:|Test Files|Snapshots:|Time:|Test run|"
        r"added \d+ packages|Successfully installed|Successfully built|"
        r"#\d+ DONE|\d+ files? changed|PASS\s+|ok\s+|test result:|"
        r"Ran \d+ tests|\d+ passing|\d+ failing)"
    )
    chosen = [f"{line} (x{n})" if n > 1 else line for line, n in findings.items()]
    chosen.extend(
        dict.fromkeys(
            line
            for line in lines
            if (_SUMMARY.search(line) or extra.search(line.strip()))
            and line not in findings
            and not line.startswith("test_")
            and not re.search(r" PASSED\s+\[", line)
        )
    )
    if not findings:
        # Preserve the final count while removing pytest progress and dividers.
        for line in reversed(lines):
            if re.fullmatch(r"=*\s*\d+ passed(?:, .+)? in [0-9.]+s\s*=*", line):
                return line.strip("= ")
    if not chosen and len(lines) > 8:
        return f"{len(lines)} lines (last 5)\n" + "\n".join(lines[-5:])
    return "\n".join(chosen or lines)


def observe(job, after=0, budget=4096, view="raw", match="", wait=0):
    if view not in {"raw", "summary", "errors", "search", "status"}:
        raise PolicyError("invalid view")
    if (
        not 32 <= budget <= 100000
        or after < 0
        or not 0 <= wait <= 60
        or len(match) > 256
    ):
        raise PolicyError("invalid cursor, byte budget, wait or match")
    if view == "search" and not match:
        raise PolicyError("search needs a literal match")
    deadline = time.monotonic() + wait
    with job.changed:
        while True:
            with job._lock:
                end = job._total
                if after > end:
                    raise PolicyError("cursor ahead of output")
                start = end - len(job._buf)
                pos = max(after, start)
                done = not job.is_running
                data = (
                    bytes(job._buf[pos - start :]) if view != "status" or match else b""
                )
            # A running stream can end in a partial UTF-8 code point.
            dec = codecs.getincrementaldecoder("utf-8")("replace")
            text = dec.decode(data, final=done)
            upto = end - len(dec.getstate()[0])
            ready = match in text if match else (bool(text) and view != "status")
            remaining = deadline - time.monotonic()
            if ready or done or remaining <= 0:
                break
            job.changed.wait(remaining)
    result = {
        "id": job.id,
        "status": job.status,
        "exit": job.returncode,
        "total": end,
        "next": pos,
        "lost": max(0, start - after),
    }
    if job.incomplete:
        result["incomplete"] = True
    if match:
        result["matched"] = ready
    if view == "status":
        return result
    if view == "raw":
        cut = data[:budget]
        decode = codecs.getincrementaldecoder("utf-8")("replace")
        shown = decode.decode(cut, final=done and len(cut) == len(data))
        result["next"] = pos + len(cut) - len(decode.getstate()[0])
        shown = scrub(shown)
    else:
        clean = scrub(text)
        if view == "errors":
            shown = "\n".join(diagnostics(clean))
        elif view == "search":
            shown = "\n".join(s for s in clean.splitlines() if match in s)
        else:
            shown = summarize(clean)
        result["next"] = upto
        result["raw_after"] = pos
    encoded = shown.encode()
    if len(encoded) > budget:
        result["truncated"] = True
    result["text"] = encoded[:budget].decode("utf-8", "ignore")
    result["more"] = result["next"] < end
    return result
