"""Exercise the real ASGI server and two distinct HTTP sessions."""

import asyncio
import json
import os
import socket
import subprocess
import sys

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def test_reconnect(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    token = os.urandom(24).hex()
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "local_terminal_mcp",
            "--root",
            str(tmp_path),
            "--compact",
            "--transport",
            "http",
            "--port",
            str(port),
            "--allow-commands",
            "echo,sleep",
        ],
        env={**os.environ, "LTMCP_AUTH_TOKEN": token},
    )
    try:
        async with httpx2.AsyncClient(trust_env=False) as http:
            for _ in range(150):
                assert proc.poll() is None
                try:
                    if (await http.get(base + "/healthz")).status_code == 200:
                        break
                except httpx2.ConnectError:
                    pass
                await asyncio.sleep(0.1)
            else:
                raise AssertionError("server failed to start")
            assert (await http.post(base + "/mcp")).status_code == 401
            http.headers["Authorization"] = "Bearer " + token
            assert (await http.get(base + "/mcp/gallery")).status_code == 404

            async def call(tool, **request):
                async with (
                    streamable_http_client(base + "/mcp", http_client=http) as streams,
                    ClientSession(*streams) as client,
                ):
                    await client.initialize()
                    assert len((await client.list_tools()).tools) == 4
                    response = await client.call_tool(tool, {"request": request})
                    assert not response.is_error
                    return json.loads(response.content[0].text)

            job = await call("terminal_execute", command="sleep 0.4")
            final = await call("terminal_observe", id=job["id"], wait=3)
            assert final["status"] == "succeeded"
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
