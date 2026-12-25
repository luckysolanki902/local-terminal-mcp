"""Measure a fresh process through MCP initialization and verify live tools."""

import asyncio
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def sample(executable):
    windows = os.name == "nt"
    command = "git --version" if windows else "echo verified"
    params = StdioServerParameters(
        command=str(executable.resolve()),
        args=[
            "--compact",
            "--root",
            str(Path.cwd()),
            "--allow-commands",
            "git" if windows else "echo",
        ],
    )
    start = time.perf_counter()
    async with (
        asyncio.timeout(45),
        stdio_client(params) as streams,
        ClientSession(*streams) as session,
    ):
        init = await session.initialize()
        ready = time.perf_counter()
        assert init.server_info.name == "cmdjet"
        assert len((await session.list_tools()).tools) == 4
        msg = await session.call_tool(
            "terminal_execute",
            {"request": {"command": command, "brief": True, "wait": 5}},
        )
        assert not msg.is_error
        output = msg.content[0].text.strip()
        assert output.startswith("git version ") if windows else output == "verified"
        return [round(1000 * (t - start), 2) for t in (ready, time.perf_counter())]


async def main():
    target, output = sys.argv[1:3]
    exe = Path(target)
    samples = [
        await sample(exe) for _ in range(int(sys.argv[3]) if len(sys.argv) > 3 else 11)
    ]
    result = {
        "system": platform.system(),
        "arch": platform.machine(),
        "bytes": exe.stat().st_size,
        "first_ready_ms": samples[0][0],
        "median_ready_ms": statistics.median(r[0] for r in samples),
        "command": "git --version" if os.name == "nt" else "echo verified",
        "median_command_ms": statistics.median(r[1] for r in samples),
        "samples_ready_command_ms": samples,
    }
    print(json.dumps(result))
    Path(output).write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
