"""Check the compact tools over real stdio on Windows, Linux and macOS."""

import asyncio
import io
import json
import os
import sys
from types import SimpleNamespace

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from cmdjet import lite
from cmdjet.__main__ import main
from cmdjet.config import ServerConfig
from cmdjet.jobs import JobManager
from cmdjet.policy import Policy, PolicyError


@pytest.fixture
def config(tmp_path):
    return ServerConfig(policy=Policy(tmp_path, allowed_commands=frozenset({"git"})))


@pytest.fixture
def server(config):
    instance = lite.Lite(config)
    yield instance
    instance.jobs.shutdown()


def rpc(method, params=None):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}


@pytest.mark.parametrize(
    "msg",
    [
        None,
        [],
        {},
        {"jsonrpc": "2.0", "method": "initialize", "id": True},
        rpc("initialize"),
        rpc("tools/call"),
        rpc("tools/list"),
        rpc("ping", [1]),
    ],
)
def test_reject_before_init(server, msg):
    assert "error" in server.handle(msg)
    assert not server.initialized and not server.jobs.list()


def test_protocol(server):
    assert server.handle(rpc("ping")) == {"result": {}}
    initialize = rpc("initialize", {"protocolVersion": "future"})
    assert server.handle(initialize)["result"]["protocolVersion"] == lite.VERSIONS[0]
    assert server.handle(initialize)["error"]["code"] == -32601
    assert len(server.handle(rpc("tools/list"))["result"]["tools"]) == 4
    assert server.handle(rpc("unknown"))["error"]["code"] == -32601
    for topic in ("plan", "manage", "execute", "observe"):
        result = server.handle(
            rpc("tools/call", {"name": "terminal_help", "arguments": {"topic": topic}})
        )["result"]
        assert result["structuredContent"]["type"] == "object"


@pytest.mark.parametrize(
    "args",
    [
        [],
        {},
        {"request": None},
        {"request": {"command": "git --version"}, "extra": 1},
        {"request": {"command": "git --version", "timeout": True}},
        {"request": {"command": "git --version", "cwd": ".."}},
        {"request": {"command": "git --version; git status"}},
        {"request": {"command": "unknown"}},
        {"request": {"command": "git", "interactive": True}},
        {"request": {"steps": [{"id": "bad", "command": "unknown"}]}},
    ],
)
def test_invalid_calls_never_run(server, args):
    result = server.call({"name": "terminal_execute", "arguments": args})
    assert result["isError"] and not server.jobs.list()


def test_framing(monkeypatch, config):
    frames = [
        b"{",
        b"\xff",
        b'{"method":"notifications/initialized","jsonrpc":"2.0"}',
        json.dumps(rpc("ping")).encode(),
        b"x" * (lite.MAX_FRAME + 1),
    ]
    source = io.BytesIO(b"\n".join(frames))
    output = io.BytesIO()
    with monkeypatch.context() as ctx:
        ctx.setattr(sys, "stdin", SimpleNamespace(buffer=source))
        ctx.setattr(sys, "stdout", SimpleNamespace(buffer=output))
        lite.run(config)
    results = [json.loads(line) for line in output.getvalue().splitlines()]
    assert [r.get("error", {}).get("code") for r in results] == [
        -32700,
        -32700,
        None,
        -32600,
    ]
    assert results[2]["id"] == 1


def test_no_http():
    assert main(["--lite", "--transport", "http", "--auth-token", "a" * 32]) == 2


@pytest.mark.parametrize("mode", ["--compact", "--lite"])
async def test_tools_e2e(mode, tmp_path):
    options = StdioServerParameters(
        command=sys.executable,
        args=["-m", "cmdjet", mode, "--root", str(tmp_path), "--allow-commands", "git"],
    )
    async with (
        asyncio.timeout(40),
        stdio_client(options) as streams,
        ClientSession(*streams) as client,
    ):
        await client.initialize()
        names = {t.name for t in (await client.list_tools()).tools}
        assert names == {
            "terminal_" + n for n in ("execute", "manage", "observe", "help")
        }

        async def run(name, **args):
            return await client.call_tool("terminal_" + name, {"request": args})

        results = await asyncio.gather(
            *(run("execute", command="git --version", wait=5) for _ in range(3))
        )
        for result in results:
            assert not result.is_error
            data = json.loads(result.content[0].text)
            assert data["text"].startswith("git version ")
            observed = await run("observe", id=data["id"], after=data["next"])
            assert json.loads(observed.content[0].text)["text"] == ""
        jobs = await run("manage", op="list")
        assert len(json.loads(jobs.content[0].text)["jobs"]) == 3
        assert (await run("execute", command="denied")).is_error
        plan = await run("execute", steps=[{"id": "one", "command": "git --version"}])
        assert "plan" in json.loads(plan.content[0].text)


@pytest.mark.skipif(os.name != "nt", reason="Windows process handling")
def test_windows(tmp_path):
    policy = Policy(tmp_path, allowed_commands=frozenset({"python", "git"}))
    manager = JobManager(2)
    try:
        for command in (r".\git --version", r"C:\bin\git --version", "git.cmd"):
            with pytest.raises(PolicyError):
                manager.start(policy, command, "", 5, None, None)
        command = 'python -c "import time; time.sleep(30)"'
        slow = manager.start(policy, command, "", 1, None, None)
        cancelled = manager.start(policy, command, "", 10, None, None)
        manager.cancel(cancelled.id)
        assert cancelled.complete.wait(8) and cancelled.status == "cancelled"
        assert slow.complete.wait(8) and slow.status == "timed_out"
    finally:
        manager.shutdown()
