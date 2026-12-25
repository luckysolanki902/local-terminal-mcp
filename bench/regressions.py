"""Historical regressions. Run only inside the prepared disposable lab."""

import asyncio
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from contextlib import AsyncExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from run import (
    LAB,
    TOOLS,
    ClientSession,
    StdioServerParameters,
    invoke,
    stdio_client,
    tokens,
)

FLAGS = "pytest -q -o asyncio_default_fixture_loop_scope=function "
CASES = {
    "flask": (
        FLAGS + "flask/tests/test_basic.py",
        "test_run_from_config",
        "invalid literal for int",
    ),
    "jinja": (
        FLAGS + "jinja/tests/test_regression.py",
        "test_load_parameter_when_set_in_all_if_branches",
        "'a' is undefined",
    ),
    "hiredis": (
        "make -C hiredis -B CFLAGS=-Werror libhiredis.a",
        "ffc.h:3257",
        "static-in-inline",
    ),
}


def report(data):
    for name in dict.fromkeys(r["client"] for r in data["rows"]):
        for project in CASES:
            rows = [
                r
                for r in data["rows"]
                if r["client"] == name and r["project"] == project
            ]
            if rows:
                print(
                    name,
                    project,
                    len(rows),
                    sum(r["answered"] for r in rows),
                    sum(r["correct"] for r in rows),
                    round(statistics.median(r["ms"] for r in rows), 1),
                    statistics.median(r["tokens"] for r in rows),
                )


async def run():
    result = {"projects": {}, "rows": []}
    for p in CASES:
        result["projects"][p] = subprocess.check_output(  # noqa: S603
            [shutil.which("git"), "-C", p, "rev-parse", "HEAD"], text=True
        ).strip()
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
            for name, (exe, args) in TOOLS.items():
                args = ["git,pytest,make" if x == "git,pytest" else x for x in args]
                streams = await stack.enter_async_context(
                    stdio_client(
                        StdioServerParameters(
                            command=exe, args=args, cwd=str(LAB), env=env
                        )
                    )
                )
                c = await stack.enter_async_context(ClientSession(*streams))
                await c.initialize()
                await c.list_tools()
                clients[name] = c
            names = list(clients)
            for i in range(int(os.getenv("ROUNDS", "6"))):
                for j, (project, (cmd, location, cause)) in enumerate(CASES.items()):
                    for k in range(len(names)):
                        name = names[(i + j + k) % len(names)]
                        start = time.perf_counter()
                        try:
                            text, ok = await asyncio.wait_for(
                                invoke(name, clients[name], cmd, env), 25
                            )
                            answered = bool(text.strip())
                        except Exception as e:
                            text, ok, answered = type(e).__name__, False, False
                        ms = round(1000 * (time.perf_counter() - start), 2)
                        loc = location in text
                        reason = cause in text
                        result["rows"].append(
                            dict(
                                project=project,
                                client=name,
                                round=i + 1,
                                ms=ms,
                                tokens=tokens(text),
                                answered=answered,
                                adapter_ok=ok,
                                location=loc,
                                cause=reason,
                                correct=loc and reason,
                            )
                        )
                        Path("regressions.json").write_text(
                            json.dumps(result, indent=2) + "\n"
                        )
                        if not (loc and reason):
                            print("MISS", name, project, text[:150], flush=True)
            report(result)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        report(json.loads(Path(sys.argv[1]).read_text()))
    else:
        asyncio.run(run())
