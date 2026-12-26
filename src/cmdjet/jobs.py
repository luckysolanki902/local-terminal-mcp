"""Background job execution: run long commands without blocking the MCP request.

A synchronous ``run_command`` is bounded by the connector's own request timeout
— ChatGPT drops a tool call after a minute or two — so anything slow (a pip
install, an asset build, a long extraction) must run detached. :class:`JobManager`
spawns such commands in their own process group, captures their combined
output, enforces a wall-clock timeout, and lets the model poll, list and cancel
them. Jobs run in parallel; each is independent.

Authorization is identical to ``run_command``: the command is structure-checked
and authorized (allowlist / approval) *before* anything is spawned, so a
background job can never bypass the policy.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field

from .allowlist import DynamicAllowlist
from .approvals import Approver
from .environment import child_env, resolve_program
from .executor import _authorize
from .output import CaptureFilter
from .policy import Policy, PolicyError

# Default per-job wall-clock timeout: 10 minutes.
DEFAULT_JOB_TIMEOUT = 600
# Hard ceiling so a bad `timeout_seconds` can't pin a process forever. A job may
# request up to 12 hours; anything larger is clamped to this.
MAX_JOB_TIMEOUT = 12 * 3600
# How much combined output to retain per job. Long builds emit a lot; we keep
# the most recent bytes (the tail), where errors and final status surface.
MAX_CAPTURE_BYTES = 2_000_000
# Grace period between SIGTERM and SIGKILL when stopping a job.
_KILL_GRACE_SECONDS = 5.0
# Bound on tracked jobs, so finished jobs are eventually reaped from memory.
MAX_JOBS = 100

# Statuses that mean the job is no longer running.
TERMINAL = frozenset({"succeeded", "failed", "timed_out", "cancelled", "error"})


@dataclass
class Job:
    """One background command, its process, and its captured output."""

    id: str
    command: str
    cwd: str
    timeout: int
    status: str = "running"
    returncode: int | None = None
    pid: int | None = None
    started_at: float = field(default_factory=time.time)
    ended_at: float | None = None
    _buf: bytearray = field(default_factory=bytearray, repr=False)
    _filter: CaptureFilter = field(default_factory=CaptureFilter, repr=False)
    _total: int = 0
    _proc: subprocess.Popen | None = field(default=None, repr=False)
    _cancel: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    changed: threading.Condition = field(
        default_factory=threading.Condition, repr=False
    )
    drained: threading.Event = field(default_factory=threading.Event, repr=False)
    complete: threading.Event = field(default_factory=threading.Event, repr=False)
    master: int | None = None
    incomplete: bool = False
    revision: str | None = None
    history_error: bool = False

    # -- output buffering --------------------------------------------------

    def append(self, chunk: bytes) -> None:
        with self._lock:
            self._total += len(chunk)
            self._buf += self._filter.feed(chunk)
            excess = len(self._buf) - MAX_CAPTURE_BYTES
            if excess > 0:
                del self._buf[:excess]
        with self.changed:
            self.changed.notify_all()

    def output_tail(self, max_bytes: int) -> tuple[str, int, int]:
        """Return (text, shown_bytes, total_bytes) for the most recent output."""
        with self._lock:
            data = bytes(self._buf)
            total = self._total
        if max_bytes and len(data) > max_bytes:
            data = data[-max_bytes:]
        text = data.decode("utf-8", "replace")
        return text, len(data), total

    # -- derived views -----------------------------------------------------

    def elapsed(self) -> float:
        return (self.ended_at or time.time()) - self.started_at

    @property
    def is_running(self) -> bool:
        return self.status not in TERMINAL


class JobManager:
    """Spawns and tracks background jobs. Thread-safe; jobs run in parallel."""

    def __init__(self, capacity=8, history=None) -> None:
        self.history = history
        self.closed = False
        self._slots = threading.BoundedSemaphore(capacity)
        self._jobs: dict[str, Job] = {}
        self._mlock = threading.Lock()

    # -- lifecycle ---------------------------------------------------------

    def start(
        self,
        policy: Policy,
        command: str,
        cwd: str,
        timeout: int,
        store: DynamicAllowlist | None,
        approver: Approver | None,
        *,
        interactive: bool = False,
    ) -> Job:
        """Authorize ``command`` and launch it detached. Raises PolicyError.

        Authorization (allowlist / approval) happens here, before the process
        is spawned, exactly as for ``run_command``.
        """
        argv = policy.parse_structure(command)
        if "/" in argv[0]:
            raise PolicyError(f"program {argv[0]!r} must be a bare name, not a path")
        _authorize(policy, argv, command, store, approver)
        resolve_program(argv)

        workdir = policy.resolve_path(cwd) if cwd else policy.root
        if not workdir.is_dir():
            raise PolicyError(f"working directory {cwd!r} is not a directory")

        secs = int(timeout) if timeout else DEFAULT_JOB_TIMEOUT
        secs = max(1, min(secs, MAX_JOB_TIMEOUT))

        job = Job(
            id=uuid.uuid4().hex[:12],
            command=command,
            cwd=str(workdir),
            timeout=secs,
        )
        if self.history:
            from .history import revision

            job.revision = revision(policy.root)
        if self.closed:
            raise PolicyError("job runner closed")
        if not self._slots.acquire(blocking=False):
            raise PolicyError("job capacity reached")
        master = slave = None
        try:
            if interactive:
                import pty

                master, slave = pty.openpty()
            proc = subprocess.Popen(  # noqa: S603 - policy-authorized argv
                argv,
                cwd=str(workdir),
                stdin=slave if interactive else subprocess.DEVNULL,
                stdout=slave if interactive else subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=child_env(),
                start_new_session=os.name == "posix",
                bufsize=0,
            )
            job.master = master
        except Exception as exc:
            self._slots.release()
            if master is not None:
                os.close(master)
            if isinstance(exc, FileNotFoundError):
                raise PolicyError(
                    f"program {argv[0]!r} was not found on PATH"
                ) from None
            raise PolicyError(f"could not start job: {exc}") from None
        finally:
            if slave is not None:
                os.close(slave)

        job._proc = proc
        job.pid = proc.pid
        with self._mlock:
            self._prune_locked()
            self._jobs[job.id] = job
        threading.Thread(target=self._pump, args=(job, proc), daemon=True).start()
        threading.Thread(target=self._monitor, args=(job, proc), daemon=True).start()
        if self.closed:
            self.cancel(job.id)
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list(self) -> list[Job]:
        with self._mlock:
            jobs = list(self._jobs.values())
        return sorted(jobs, key=lambda j: j.started_at, reverse=True)

    def cancel(self, job_id: str) -> Job | None:
        """Terminate a running job's process group. Returns the Job, or None."""
        job = self._jobs.get(job_id)
        if job is None or not job.is_running or job._proc is None:
            return job
        job._cancel = True
        self._kill(job._proc)
        return job

    def wait(self, job_id: str, timeout: float) -> Job | None:
        """Block until the job finishes or ``timeout`` seconds elapse."""
        job = self._jobs.get(job_id)
        if job is None:
            return None
        job.complete.wait(max(0, timeout))
        return job

    def send(self, job_id, text):
        job = self.get(job_id)
        if not job or len(text.encode()) > 4096:
            raise PolicyError("unknown job or oversized input")
        with job._lock:
            if not job.is_running or job.master is None:
                raise PolicyError("no active PTY")
            fd = os.dup(job.master)
        try:
            import select

            if not select.select([], [fd], [], 0.25)[1]:
                raise PolicyError("PTY not ready")
            return os.write(fd, text.encode())
        finally:
            os.close(fd)

    def _pump(self, job, proc):
        try:
            fd = job.master if job.master is not None else proc.stdout.fileno()
            while chunk := os.read(fd, 16384):
                job.append(chunk)
        except OSError:
            pass
        finally:
            if proc.stdout:
                proc.stdout.close()
            with job._lock:
                if job.master is not None:
                    os.close(job.master)
                    job.master = None
            job.drained.set()

    def _monitor(self, job: Job, proc: subprocess.Popen) -> None:
        """Wait for the process, enforcing the timeout, then set final status."""
        # Wait on exit directly. A separate deadline avoids timed wait polling
        # and still fires when a descendant keeps the output pipe open.
        expired = threading.Event()

        def expire():
            if proc.poll() is None:
                expired.set()
                self._kill(proc)

        timer = threading.Timer(job.timeout, expire)
        timer.start()
        try:
            rc = proc.wait()
        finally:
            timer.cancel()
        timed_out = expired.is_set()
        if not job.drained.wait(0.25):
            job.incomplete = True
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            job.drained.wait(0.5)
        job.returncode = rc
        job.ended_at = time.time()
        if job._cancel:
            job.status = "cancelled"
        elif timed_out:
            job.status = "timed_out"
            job.append(f"\n[job timed out after {job.timeout}s]\n".encode())
        else:
            job.status = "succeeded" if rc == 0 else "failed"

        if self.history:
            try:
                self.history.save(job)
            except Exception:
                job.history_error = True
        self._slots.release()
        job.complete.set()
        with job.changed:
            job.changed.notify_all()

    def shutdown(self):
        self.closed = True
        for job in self.list():
            if job.is_running:
                self.cancel(job.id)

    def _kill(self, proc: subprocess.Popen) -> None:
        """SIGTERM the process group, then SIGKILL if it doesn't exit in time."""
        if os.name == "nt":
            if proc.poll() is not None:
                return
            try:
                subprocess.run(  # noqa: S603
                    [
                        os.path.join(
                            os.environ["SystemRoot"], "System32", "taskkill.exe"
                        ),
                        "/T",
                        "/F",
                        "/PID",
                        str(proc.pid),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            if proc.poll() is None:
                proc.kill()
            return
        try:
            pgid = os.getpgid(proc.pid)
        except (ProcessLookupError, OSError):
            return
        try:
            os.killpg(pgid, signal.SIGTERM)
        except (ProcessLookupError, OSError):
            return
        deadline = time.time() + _KILL_GRACE_SECONDS
        while time.time() < deadline:
            if proc.poll() is not None:
                return
            time.sleep(0.1)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass

    def _prune_locked(self) -> None:
        """Drop oldest finished jobs once the table is full (caller holds lock)."""
        if len(self._jobs) < MAX_JOBS:
            return
        finished = sorted(
            (j for j in self._jobs.values() if not j.is_running),
            key=lambda j: j.ended_at or 0.0,
        )
        for job in finished:
            if len(self._jobs) < MAX_JOBS:
                break
            self._jobs.pop(job.id, None)
