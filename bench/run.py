"""Run from a prepared lab, never a personal checkout. See bench/README.md."""

import asyncio
import json
import os
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import tiktoken
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

LAB = Path.cwd()
ENC = tiktoken.get_encoding("o200k_base")
TOOLS = {
    "Terminal 2": (
        sys.executable,
        [
            "-m",
            "local_terminal_mcp",
            "--compact",
            "--root",
            str(LAB),
            "--allow-commands",
            "git,pytest",
        ],
    ),
    "Desktop Commander": ("node", ["node_modules/.bin/desktop-commander"]),
    "Forge": ("node", ["forge.mjs"]),
    "Context Mode": (
        "node",
        ["node_modules/context-mode/server.mjs", "--agent", "codex"],
    ),
}
PROJECTS = {
    "click": ("tests/test_arguments.py", 42),
    "itsdangerous": ("tests/test_itsdangerous/test_signer.py", 17),
    "ltm": ("tests/test_policy.py", 31),
}


def tokens(s):
    return len(ENC.encode_ordinary(s))


async def invoke(name, client, cmd, env):
    args = shlex.split(cmd)
    if name in ("Shell", "RTK"):
        proc = await asyncio.create_subprocess_exec(
            *(([str(LAB / "rtk")] if name == "RTK" else []) + args),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )
        try:
            raw, _ = await proc.communicate()
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
        return raw.decode(errors="replace"), proc.returncode == 0
    if name == "Terminal 2":
        tool = "terminal_execute"
        params = {
            "request": {"command": cmd, "wait": 15, "view": "summary", "brief": True}
        }
    elif name == "Forge":
        tool = "run_command"
        params = {
            "command": args[0],
            "args": args[1:],
            "cwd": str(LAB),
            "timeout": 15000,
        }
    elif name == "Desktop Commander":
        tool = "start_process"
        params = {"command": cmd, "timeout_ms": 15000, "shell": "/bin/bash"}
    else:
        tool = "ctx_execute"
        params = {"language": "shell", "code": cmd, "timeoutMs": 15000}
    r = await client.call_tool(tool, params)
    return "\n".join(getattr(c, "text", "") for c in r.content), not r.is_error


def report(data):
    for task in ("revision", "tests", "verbose"):
        for name in data["startup"]:
            rows = [
                r for r in data["rows"] if r["client"] == name and r["task"] == task
            ]
            good = [r for r in rows if r["correct"]]
            print(
                task,
                name,
                len(good),
                "/",
                len(rows),
                "tool responses",
                sum(r["ok"] for r in rows),
                "ms/tokens",
                *[
                    statistics.median(r[k] for r in good) if good else None
                    for k in ("ms", "tokens")
                ],
            )


async def run():
    out = {"startup": {}, "projects": {}, "rows": []}
    tasks = []
    for project, (suite, n) in PROJECTS.items():
        sha = subprocess.check_output(  # noqa: S603 - fixed project list
            [shutil.which("git"), "-C", project, "rev-parse", "HEAD"], text=True
        ).strip()
        out["projects"][project] = sha
        tasks.append(
            (
                project,
                "verbose",
                "pytest -v -o asyncio_default_fixture_loop_scope=function "
                f"{project}/{suite}",
                f"{n} passed",
            )
        )
        tasks.extend(
            [
                (
                    project,
                    "revision",
                    f"git -C {project} rev-parse --short HEAD",
                    sha[:7],
                ),
                (
                    project,
                    "tests",
                    "pytest -q -o asyncio_default_fixture_loop_scope=function "
                    f"{project}/{suite}",
                    f"{n} passed",
                ),
            ]
        )
    with TemporaryDirectory() as home:
        env = dict(
            HOME=home,
            PATH=str(LAB / ".venv/bin") + ":" + os.environ["PATH"],
            SHELL="/bin/bash",
            NO_COLOR="1",
            DO_NOT_TRACK="1",
            DISABLE_TELEMETRY="true",
            NODE_NO_WARNINGS="1",
        )
        async with AsyncExitStack() as stack:
            clients = {"Shell": None, "RTK": None}
            out["startup"] = {"Shell": None, "RTK": None}
            for name, (exe, args) in TOOLS.items():
                start = time.perf_counter()
                r, w = await stack.enter_async_context(
                    stdio_client(
                        StdioServerParameters(
                            command=exe, args=args, cwd=str(LAB), env=env
                        )
                    )
                )
                client = await stack.enter_async_context(ClientSession(r, w))
                await client.initialize()
                tools = (await client.list_tools()).tools
                out["startup"][name] = {
                    "ms": round((time.perf_counter() - start) * 1000, 2),
                    "tools": len(tools),
                    "tokens": tokens(
                        json.dumps(
                            [
                                t.model_dump(mode="json", exclude_none=True)
                                for t in tools
                            ],
                            separators=(",", ":"),
                        )
                    ),
                }
                clients[name] = client
            names = list(clients)
            for cycle in range(int(os.getenv("ROUNDS", "6"))):
                for i, (project, task, cmd, expected) in enumerate(tasks):
                    for j in range(len(names)):
                        name = names[(cycle + i + j) % len(names)]
                        start = time.perf_counter()
                        try:
                            text, ok = await asyncio.wait_for(
                                invoke(name, clients[name], cmd, env), 25
                            )
                        except Exception as e:
                            text, ok = type(e).__name__, False
                        elapsed = round(1000 * (time.perf_counter() - start), 2)
                        answer = text
                        if name == "Forge" and ok:
                            doc = json.loads(text)
                            answer = doc["output"]
                            ok = doc["exitCode"] == 0
                        if name == "Terminal 2" and ok and text.startswith("{"):
                            doc = json.loads(text)
                            answer = doc["text"]
                            ok = doc["status"] == "succeeded"
                        correct = ok and bool(
                            re.search(
                                r"(?<!\w)" + re.escape(expected) + r"(?!\w)", answer
                            )
                        )
                        row = dict(
                            client=name,
                            project=project,
                            task=task,
                            round=cycle + 1,
                            ms=elapsed,
                            tokens=tokens(text),
                            correct=correct,
                            ok=ok,
                        )
                        if not correct:
                            print("MISS", name, project, task, text[:220], flush=True)
                        out["rows"].append(row)
                        Path("results.json").write_text(
                            json.dumps(out, indent=2) + "\n"
                        )
            report(out)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        report(json.loads(Path(sys.argv[1]).read_text()))
    else:
        asyncio.run(run())
