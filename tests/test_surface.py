"""Exercise actual registered MCP tools, CLI dispatch and HTTP endpoints."""

import base64
import json
import sys
from io import StringIO

import pytest
import uvicorn
from starlette.testclient import TestClient

from cmdjet import server
from cmdjet.__main__ import main
from cmdjet.approvals import Decision, TTYApprover
from cmdjet.config import ServerConfig
from cmdjet.policy import Policy

PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1"
    "HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def test_cli(tmp_path, monkeypatch, capsys):
    args = [
        "--root",
        str(tmp_path),
        "--compact",
        "--transport",
        "http",
        "--host",
        "127.0.0.1",
        "--port",
        "8800",
        "--auth",
        "bearer",
        "--auth-token",
        "z" * 32,
        "--mcp-path",
        "/private",
        "--allowed-hosts",
        "one.test, two.test",
        "--allow-commands",
        "echo,git",
        "--approval",
        "file",
        "--approvals-dir",
        str(tmp_path.parent / "queue"),
        "--approval-timeout",
        "11",
        "--allowlist-file",
        str(tmp_path.parent / "allowed.json"),
        "--image-gen-cmd",
        "false",
        "--image-timeout",
        "7",
        "--inbox",
        str(tmp_path / "in"),
        "--inbox-ttl-days",
        "1",
        "--max-jobs",
        "3",
    ]
    assert main([*args, "--doctor"]) == 0
    output = capsys.readouterr().out
    assert json.loads(output)["max_jobs"] == 3 and "z" * 32 not in output
    assert main(["--root", str(tmp_path), "--max-jobs", "0"]) == 2
    configs = []
    monkeypatch.setattr(server, "run", configs.append)
    assert main(args) == 0
    cfg = configs[0]
    assert cfg.allowed_hosts == ["one.test", "two.test"]
    assert cfg.port == 8800 and cfg.image_timeout == 7
    assert server.build_store(cfg)
    assert server.build_approver(cfg).timeout_seconds == 11
    cfg.approval_mode = "tty"
    assert isinstance(server.build_approver(cfg), TTYApprover)
    cfg.approval_mode = "none"
    assert server.build_approver(cfg).request("x", "x") == Decision.DENY
    assert server._transport_security(cfg).enable_dns_rebinding_protection


def test_local_decisions(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("LTMCP_APPROVALS_DIR", raising=False)
    monkeypatch.delenv("CMDJET_APPROVALS_DIR", raising=False)
    assert main(["approvals"]) == 2
    monkeypatch.setenv("CMDJET_APPROVALS_DIR", str(tmp_path))
    assert main(["approvals"]) == 0
    key = "a" * 12
    (tmp_path / "requests" / (key + ".json")).write_text('{"command":"example"}')
    assert main(["approvals"]) == 0
    assert "example" in capsys.readouterr().out
    for args, expected in [
        (["approve"], "once"),
        (["approve", "--always"], "always"),
        (["deny"], "deny"),
    ]:
        assert main([*args, key]) == 0
        assert (
            json.loads((tmp_path / "decisions" / (key + ".json")).read_text())[
                "decision"
            ]
            == expected
        )
    monkeypatch.setattr(sys, "stdin", StringIO("o\n"))
    assert TTYApprover().request("x", "x") == Decision.ONCE
    sys.stdin.close()
    monkeypatch.setattr(sys, "stdin", StringIO(""))
    assert TTYApprover().request("x", "x") == Decision.DENY


@pytest.fixture
def full(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "a.png").write_bytes(base64.b64decode(PNG))
    m = server.build_server(
        ServerConfig(
            policy=Policy(
                tmp_path,
                allow_write=True,
                allowed_commands=frozenset({"echo", "sleep"}),
            ),
            inbox_dir=str(inbox),
            inbox_ttl_days=3,
            image_gen_cmd="false {prompt} {output}",
        )
    )

    async def call(tool, **args):
        r = await m.call_tool(tool, args)
        assert not r.is_error
        return "".join(x.text for x in r.content if x.type == "text")

    yield call
    m.shutdown_jobs()


async def test_sessions_and_jobs(full):
    assert "no background" in await full("list_jobs")
    session = (await full("open_terminal", name="testing")).split("'")[1]
    assert session in await full("list_terminals")
    for command, expected in [
        ("cd inbox", "cwd: inbox"),
        ("pwd", "inbox"),
        ("echo worked", "worked"),
        ("cd a.png", "refused"),
        ("cd ../../", "refused"),
        ("false", "refused"),
        ("echo a | cat", "refused"),
    ]:
        assert expected in await full("run_command", command=command, session=session)
    assert "refused" in await full(
        "run_command", command="echo x", cwd="../../", session=session
    )
    assert "done" in await full(
        "run_command", command="echo done", cwd=".", session=session
    )
    assert "closed" in await full("close_terminal", session=session)
    assert "unknown" in await full("run_command", command="pwd", session=session)
    for name in ("get_job", "cancel_job", "wait_job"):
        assert "no such" in await full(name, job_id="unknown")
    assert "refused" in await full("start_job", command="false")
    for command in ("echo complete", "sleep 10"):
        job = (await full("start_job", command=command)).split()[2]
        assert job in await full("list_jobs")
        if command.startswith("sleep"):
            assert "running" in await full("get_job", job_id=job)
            assert job in await full("cancel_job", job_id=job)
            assert "cancelled" in await full("wait_job", job_id=job)
        else:
            assert "complete" in await full("wait_job", job_id=job)
            assert "finished" in await full("cancel_job", job_id=job)


async def test_files(full, tmp_path):
    await full("write_file", path="file", content="hello")
    assert "hello" in await full("read_file", path="file")
    assert "file" in await full("list_directory")
    await full("copy_file", src="file", dest="copy")
    await full("move_file", src="copy", dest="moved")
    assert (tmp_path / "moved").read_text() == "hello"
    await full(
        "apply_patch", input="*** Begin Patch\n*** Add File: added\n+yes\n*** End Patch"
    )
    assert (tmp_path / "added").read_text().strip() == "yes"
    await full("write_file_base64", path="b.png", data_base64=PNG)
    assert "b.png" in await full("list_images")
    assert await full("read_image", path="b.png")
    assert "a.png" in await full("list_inbox")
    await full("import_file", src_name="a.png", dest="import.png")
    assert (tmp_path / "import.png").read_bytes() == base64.b64decode(PNG)
    await full("import_recent_images", dest_folder="recent")
    assert list((tmp_path / "recent").glob("*.png"))
    for tool in ("read_file", "read_image", "list_directory", "list_images"):
        assert "refused" in await full(tool, path="..")
    for tool, args in [
        ("write_file", dict(path="../x", content="hi")),
        ("write_file_base64", dict(path="x", data_base64="!")),
        ("apply_patch", dict(input="bad patch")),
        ("move_file", dict(src="file", dest="../x")),
        ("copy_file", dict(src="file", dest="../x")),
        ("import_file", dict(src_name="missing", dest="x")),
        ("import_recent_images", dict(dest_folder="../x")),
        ("generate_image", dict(prompt="fixture", output="../x")),
    ]:
        assert "refused" in await full(tool, **args)


def test_authenticated_routes(tmp_path, monkeypatch):
    cfg = ServerConfig(
        policy=Policy(tmp_path, allow_write=True),
        transport="http",
        auth_token="z" * 32,
        inbox_dir=str(tmp_path / "inbox"),
        inbox_ttl_days=1,
    )

    def serve(app, **kwargs):
        assert not kwargs["access_log"]
        with TestClient(app, headers={"Authorization": "Bearer " + "z" * 32}) as c:
            url = "/mcp/upload"
            assert (
                c.options(url, headers={"origin": "https://chatgpt.com"}).status_code
                == 204
            )
            assert c.post(url).status_code == 400
            assert c.post(url + "?path=../x", content=b"x").status_code == 403
            assert c.post(url + "?path=a.png", content=base64.b64decode(PNG)).json()[
                "ok"
            ]
            assert c.get("/mcp/download").status_code == 400
            assert c.get("/mcp/download?path=a.png&dl=1").content == base64.b64decode(
                PNG
            )
            (tmp_path / "<sub>").mkdir()
            for path in ("images", "gallery", "download"):
                assert c.get("/mcp/" + path + "?path=..").status_code == 403
            assert "a.png" in c.get("/mcp/images").text
            html = c.get("/mcp/gallery").text
            assert "a.png" in html and "<sub>" not in html

    monkeypatch.setattr(uvicorn, "run", serve)
    server.run(cfg)


async def test_compact_contract(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    m = server.build_server(
        ServerConfig(
            policy=Policy(root, allowed_commands=frozenset({"echo", "sleep", "cat"})),
            compact=True,
            history=str(tmp_path / "state"),
            pty=True,
        )
    )

    async def invoke(tool, **args):
        result = await m.call_tool("terminal_" + tool, {"request": args})
        assert not result.is_error
        return json.loads(result.content[0].text)

    try:
        for topic in ("manage", "observe", "execute", "plan"):
            assert (await m.call_tool("terminal_help", {"topic": topic})).content
        for op in ("reserve", "leases"):
            assert await invoke("manage", op=op, id="db")
        jobs = []
        for _ in range(2):
            j = await invoke("execute", command="echo hello", wait=3)
            jobs.append(j["id"])
            assert j["text"].strip() == "hello"
            assert (await invoke("observe", id=j["id"], after=j["next"]))["text"] == ""
        diff = await invoke("manage", op="compare", id=jobs[1], value=jobs[0])
        assert not any(diff.values())
        assert len((await invoke("manage", op="history"))["runs"]) == 2
        stamp = await invoke("manage", op="watch", id="missing")
        assert stamp["stamp"] == "missing"
        (root / "missing").touch()
        assert (await invoke("manage", op="watch", id="missing", value=stamp["stamp"]))[
            "changed"
        ]
        plan = await invoke("execute", steps=[dict(id="one", command="sleep 10")])
        assert (await invoke("manage", op="stop_plan", id=plan["plan"]))["cancelled"]
        j = await invoke("execute", command="cat", interactive=True)
        assert (await invoke("manage", op="send", id=j["id"], value="trace\n"))[
            "bytes"
        ] == 6
        assert (await invoke("observe", id=j["id"], match="trace", wait=2))["matched"]
        assert (await invoke("manage", op="cancel", id=j["id"]))[
            "status"
        ] == "cancelled"
        assert (await invoke("manage", op="list"))["jobs"]
        brief = await m.call_tool(
            "terminal_execute", {"request": dict(command="echo x", brief=True, wait=3)}
        )
        assert brief.content[0].text.strip() == "x"
    finally:
        m.shutdown_jobs()


@pytest.mark.parametrize(("writes", "code"), [(False, 403), (True, 413)])
def test_upload_limits(tmp_path, monkeypatch, writes, code):
    cfg = ServerConfig(
        policy=Policy(tmp_path, allow_write=writes),
        transport="http",
        auth_token="x" * 32,
    )

    def serve(app, **kwargs):
        with TestClient(app, headers={"Authorization": "Bearer " + "x" * 32}) as client:
            payload = b"x" * 25_000_001 if writes else b"x"
            assert (
                client.post("/mcp/upload?path=too-large", content=payload).status_code
                == code
            )
            assert not (tmp_path / "too-large").exists()

    monkeypatch.setattr(uvicorn, "run", serve)
    server.run(cfg)
