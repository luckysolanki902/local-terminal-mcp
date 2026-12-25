"""Paired latency and job eviction check against Git in the CI checkout."""

import asyncio
import json
import os
import platform
import shutil
import statistics
import sys
import time
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def direct(args):
    process = await asyncio.create_subprocess_exec(
        shutil.which("git"),
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    text, _ = await process.communicate()
    return process.returncode, text.decode().strip()


async def run():
    code, revision = await direct(["rev-parse", "HEAD"])
    if code or len(revision) not in (40, 64):
        raise RuntimeError("run from a checked out Git repository")
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "local_terminal_mcp",
            "--compact",
            "--root",
            str(Path.cwd()),
            "--allow-commands",
            "git",
        ],
    )
    start = time.perf_counter()
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        startup = round((time.perf_counter() - start) * 1000, 2)

        async def mcp(args):
            response = await client.call_tool(
                "terminal_execute",
                {
                    "request": {
                        "command": "git " + " ".join(args),
                        "wait": 5,
                        "view": "raw",
                    }
                },
            )
            if response.is_error:
                raise RuntimeError(response.content[0].text)
            result = json.loads(response.content[0].text)
            return result["exit"], result["text"].strip()

        results = {}
        for case, args in [
            ("revision", ["rev-parse", "HEAD"]),
            (
                "missing",
                ["rev-parse", "--verify", "refs/heads/nonexistent-" + revision],
            ),
        ]:
            samples = {"direct": [], "mcp": []}
            pair = [direct, mcp]
            for i in range(100):
                answers = {}
                for invoke in pair[:: 1 if i % 2 == 0 else -1]:
                    tick = time.perf_counter()
                    answers[invoke.__name__] = await invoke(args)
                    samples[invoke.__name__].append(
                        round((time.perf_counter() - tick) * 1000, 3)
                    )
                rc, text = answers["direct"]
                if case == "revision":
                    assert answers["mcp"] == answers["direct"] == (0, revision)
                else:
                    assert rc and text and answers["mcp"] == answers["direct"]
            results[case] = samples
        listing = await client.call_tool("terminal_manage", {"request": {"op": "list"}})
        jobs = json.loads(listing.content[0].text)["jobs"]
        assert len(jobs) == 100 and all(j["status"] == "failed" for j in jobs)
    lines = [
        f"### {platform.system()} {platform.python_version()} · startup {startup} ms",
        "",
        "| 100 samples each | median ms | p95 ms |",
        "|---|---:|---:|",
    ]
    for case, samples in results.items():
        for name, times in samples.items():
            median = statistics.median(times)
            lines.append(f"| {case} {name} | {median:.2f} | {sorted(times)[94]:.2f} |")
    print(json.dumps({"revision": revision, "startup": startup, "samples": results}))
    print("\n".join(lines))
    if summary := os.getenv("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a") as f:
            print("\n".join(lines), file=f)


if __name__ == "__main__":
    asyncio.run(run())
