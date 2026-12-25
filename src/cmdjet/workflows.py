"""Small, bounded DAG scheduler. Only static policy rules authorize batch work."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from graphlib import CycleError, TopologicalSorter
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .policy import PolicyError


class Step(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    command: str = Field(min_length=1, max_length=4096)
    after: list[str] = Field(default_factory=list, max_length=16)
    cwd: str = ""
    timeout: int = Field(default=600, ge=1, le=43200)
    resource: str = Field(default="", max_length=64)
    ready: str = Field(default="", max_length=128)


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    steps: list[Step] = Field(min_length=1, max_length=16)
    parallel: int = Field(default=4, ge=1, le=8)
    on_error: Literal["continue", "stop"] = "continue"


class Scheduler:
    def __init__(self, manager, policy, capacity):
        self.manager = manager
        self.policy = policy
        self.capacity = capacity
        self.lock = threading.RLock()
        self.runs = {}
        self.busy = set()

    def start(self, plan):
        steps = {s.id: s for s in plan.steps}
        if len(steps) != len(plan.steps):
            raise PolicyError("duplicate id")
        for s in plan.steps:
            if not set(s.after) <= steps.keys():
                raise PolicyError("unknown dependency")
            self.policy.parse_command(s.command)
            if not self.policy.resolve_path(s.cwd or ".").is_dir():
                raise PolicyError("invalid cwd")
        try:
            tuple(TopologicalSorter({s.id: s.after for s in plan.steps}).static_order())
        except CycleError:
            raise PolicyError("cyclic plan") from None
        key = uuid.uuid4().hex[:12]
        with self.lock:
            if sum(not run["finished"] for run in self.runs.values()) >= 4:
                raise PolicyError("too many active plans")
            if len(self.runs) >= 50:
                del self.runs[next(k for k, r in self.runs.items() if r["finished"])]
            state = {
                "plan": key,
                "finished": False,
                "cancelled": False,
                "steps": {i: {"status": "pending"} for i in steps},
            }
            self.runs[key] = state
        threading.Thread(target=self._drive, args=(plan, state), daemon=True).start()
        return {"plan": key}

    def status(self, key, cancel=False):
        with self.lock:
            run = self.runs.get(key)
            if not run:
                raise PolicyError("unknown plan")
            if cancel and not run["finished"]:
                run["cancelled"] = True
                ids = [v["job"] for v in run["steps"].values() if "job" in v]
            else:
                ids = []
            result = {**run, "steps": {k: dict(v) for k, v in run["steps"].items()}}
        for item in ids:
            self.manager.cancel(item)
        return result

    def _run(self, s, state):
        with self.lock:
            if state["cancelled"]:
                return "cancelled"
            job = self.manager.start(
                self.policy, s.command, s.cwd, s.timeout, None, None
            )
            state["steps"][s.id]["job"] = job.id
        if s.ready:
            with job.changed:
                while job.is_running:
                    if s.ready in job.output_tail(0)[0]:
                        return "ready"
                    job.changed.wait(0.5)
            return "failed"
        job.complete.wait()
        return job.status

    def _drive(self, plan, state):
        pending = list(plan.steps)
        active = {}
        statuses = state["steps"]
        failed = False
        try:
            with ThreadPoolExecutor(
                max_workers=min(plan.parallel, self.capacity)
            ) as pool:
                while pending or active:
                    with self.lock:
                        for s in pending[:]:
                            deps = [statuses[k]["status"] for k in s.after]
                            if state["cancelled"] or (
                                failed and plan.on_error == "stop"
                            ):
                                statuses[s.id]["status"] = "skipped"
                            elif any(v in ("pending", "running") for v in deps):
                                continue
                            elif any(v not in ("ready", "succeeded") for v in deps):
                                statuses[s.id]["status"] = "skipped"
                            elif s.resource and s.resource in self.busy:
                                if any(
                                    a.resource == s.resource for a in active.values()
                                ):
                                    continue
                                statuses[s.id]["status"] = "busy"
                                failed = True
                            else:
                                if len(active) >= min(plan.parallel, self.capacity):
                                    continue
                                if s.resource:
                                    self.busy.add(s.resource)
                                statuses[s.id]["status"] = "running"
                                active[pool.submit(self._run, s, state)] = s
                            pending.remove(s)
                    if active:
                        future = next(as_completed(active))
                        s = active.pop(future)
                        try:
                            status = future.result()
                        except (ValueError, OSError, PolicyError):
                            status = "refused"
                        with self.lock:
                            statuses[s.id]["status"] = status
                            failed |= status not in ("succeeded", "ready")
                            if status != "ready":
                                self.busy.discard(s.resource)
        finally:
            # Service steps live only for the lifetime of their plan.
            for step in plan.steps:
                obj = statuses[step.id]
                if step.ready and "job" in obj:
                    self.manager.cancel(obj["job"])
            with self.lock:
                for step in plan.steps:
                    if statuses[step.id]["status"] == "ready":
                        self.busy.discard(step.resource)
                state["finished"] = True
