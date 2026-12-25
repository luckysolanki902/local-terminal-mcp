"""Compact MCP surface with schemas on demand."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .history import History
from .jobs import JobManager
from .leases import Leases
from .output import observe
from .policy import PolicyError
from .workflows import Plan, Scheduler


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Execute(Request):
    command: str = Field(min_length=1, max_length=4096)
    cwd: str = ""
    timeout: int = Field(default=600, ge=1, le=43200)
    interactive: bool = False
    brief: bool = False
    wait: float = Field(default=0, ge=0, le=60)
    view: Literal["raw", "errors", "summary", "status"] = "raw"
    budget: int = Field(default=4096, ge=32, le=100000)
    token_budget: int = Field(default=100000, ge=32, le=100000)


class Observe(Request):
    id: str
    after: int = Field(default=0, ge=0)
    budget: int = Field(default=4096, ge=32, le=100000)
    token_budget: int = Field(default=100000, ge=32, le=100000)
    view: Literal["raw", "summary", "errors", "search", "status"] = "raw"
    match: str = Field(default="", max_length=256)
    wait: float = Field(default=0, ge=0, le=60)


class Manage(Request):
    op: Literal[
        "list",
        "cancel",
        "plan",
        "stop_plan",
        "send",
        "history",
        "compare",
        "watch",
        "reserve",
        "release",
        "leases",
    ]
    id: str = ""
    seconds: int = Field(default=300, ge=1, le=3600)
    value: str = Field(default="", max_length=4096)
    wait: float = Field(default=0, ge=0, le=60)


def attach(mcp, config, store, approver):
    policy = config.policy
    history = (
        History(policy.root, config.history, excerpts=config.history_excerpts)
        if config.history
        else None
    )
    manager = JobManager(config.max_jobs, history)
    leases = Leases()
    scheduler = Scheduler(manager, policy, config.max_jobs)
    max_bytes = min(100000, policy.max_output_bytes or 100000)

    @mcp.tool()
    def terminal_execute(request: dict):
        """Start {command,wait?,brief?} or {steps:[{id,command,after?}]}."""
        if "steps" in request:
            return scheduler.start(Plan.model_validate(request))
        arg = Execute.model_validate(request)
        if arg.interactive and (not config.pty or config.transport != "stdio"):
            raise PolicyError("interactive input requires local --pty")
        job = manager.start(
            policy,
            arg.command,
            arg.cwd,
            arg.timeout,
            store,
            approver,
            interactive=arg.interactive,
        )
        if arg.wait:
            job.complete.wait(arg.wait)
        result = observe(
            job, budget=min(arg.budget, max_bytes, arg.token_budget), view=arg.view
        )
        if (
            arg.brief
            and arg.view in ("raw", "summary")
            and result.get("text")
            and result["status"] == "succeeded"
            and not result.get("truncated")
            and not result.get("more")
            and not result["lost"]
            and not job.incomplete
            and not job.history_error
        ):
            return result["text"]
        return result

    @mcp.tool()
    def terminal_observe(request: dict) -> dict:
        """Read {id,after?,view?,match?,wait?,budget?}. Reuse next as after."""
        arg = Observe.model_validate(request)
        job = manager.get(arg.id)
        if job is None:
            raise PolicyError("unknown job")
        if not job.is_running:
            job.complete.wait(1)
        result = observe(
            job,
            arg.after,
            min(arg.budget, max_bytes, arg.token_budget),
            arg.view,
            arg.match,
            arg.wait,
        )
        if job.history_error:
            result["history_error"] = True
        return result

    @mcp.tool()
    def terminal_manage(request: dict) -> dict:
        """Use {op,id?,value?}. Manage jobs, plans, leases and history."""
        arg = Manage.model_validate(request)
        if arg.op in ("reserve", "release", "leases"):
            return leases.handle(arg.op, arg.id, arg.value, arg.seconds)
        if arg.op == "list":
            return {
                "jobs": [
                    {"id": j.id, "status": j.status, "exit": j.returncode}
                    for j in manager.list()
                ]
            }
        if arg.op == "cancel":
            job = manager.cancel(arg.id)
            if job is None:
                raise PolicyError("unknown job")
            job.complete.wait(1)
            return {"status": job.status}
        if arg.op in ("plan", "stop_plan"):
            return scheduler.status(arg.id, arg.op == "stop_plan")
        if arg.op == "send":
            if not config.pty or config.transport != "stdio":
                raise PolicyError("PTY disabled")
            return {"bytes": manager.send(arg.id, arg.value)}
        if arg.op == "watch":
            import time

            deadline = time.monotonic() + arg.wait
            while True:
                try:
                    stat = policy.resolve_path(arg.id).stat()
                    stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
                except FileNotFoundError:
                    stamp = "missing"
                if stamp != arg.value or time.monotonic() >= deadline:
                    return {"stamp": stamp, "changed": stamp != arg.value}
                time.sleep(0.1)
        if not history:
            raise PolicyError("history disabled")
        if arg.op == "history":
            return {"runs": history.recent(arg.value)}
        return history.compare(arg.id, arg.value)

    @mcp.tool()
    def terminal_help(topic: str) -> dict:
        """Get request schema for execute, observe, manage or plan."""
        schema = {
            "execute": Execute,
            "observe": Observe,
            "manage": Manage,
            "plan": Plan,
        }.get(topic)
        if not schema:
            raise PolicyError("unknown topic")
        return schema.model_json_schema()

    return manager
