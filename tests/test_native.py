"""Black-box tests of the compiled Rust preview using the Python MCP client."""

import asyncio
import json
import os
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

EXE = (
    Path(__file__).resolve().parents[1]
    / "native/target/release"
    / ("cmdjet-native.exe" if os.name == "nt" else "cmdjet-native")
)
pytestmark = pytest.mark.skipif(
    not EXE.exists(), reason="built in the native CI matrix"
)


@asynccontextmanager
async def server(root, allow="git --version,python", limit=8):
    options = StdioServerParameters(
        command=str(EXE),
        args=["--root", str(root), "--allow-commands", allow, "--max-jobs", str(limit)],
        env={"CMDJET_TEST_PRIVATE": "forbidden"},
    )
    async with (
        asyncio.timeout(60),
        stdio_client(options) as streams,
        ClientSession(*streams) as client,
    ):
        init = await client.initialize()
        assert init.server_info.version == "2.2.0"
        assert {t.name for t in (await client.list_tools()).tools} == {
            "terminal_" + s for s in ("help", "execute", "observe", "manage")
        }

        async def call(tool="execute", reject=False, **kw):
            args = kw if tool == "help" else {"request": kw}
            res = await client.call_tool("terminal_" + tool, args)
            assert bool(res.is_error) == reject, res
            if not reject:
                return res.structured_content or res.content[0].text

        yield call


@pytest.mark.parametrize(
    "args",
    [
        ["--allow-all-commands"],
        ["--allow-commands", "*"],
        ["--root", "does-not-exist"],
        ["--max-jobs", "33"],
        ["--max-jobs", "0"],
        ["--transport", "http"],
        ["--approval", "tty"],
        ["--allow-commands", "git *"],
        ["--root"],
        ["--pty"],
    ],
)
def test_fail_closed(args):
    result = subprocess.run([EXE, *args], capture_output=True, input=b"", timeout=10)
    assert result.returncode == 2 and not result.stdout


@pytest.mark.parametrize(
    "raw",
    [
        b"{",
        b"\xff",
        b"null",
        b"[]",
        b'{"id":true,"jsonrpc":"2.0","method":"ping"}',
        b"x" * 1048577,
        b"[" * 300 + b"]" * 300,
    ],
)
def test_bad_frame(raw):
    p = subprocess.run(
        [EXE], capture_output=True, input=raw + b"\n", timeout=10, check=True
    )
    assert "error" in json.loads(p.stdout)


async def test_deny(tmp_path):
    async with server(tmp_path) as call:
        for cmd in (
            "git status",
            "git --version && git",
            "git --version | cat",
            "../git",
            "/bin/git",
            "python ../x",
            "python --path=/tmp",
            "python C:/x",
            "python x; cmd",
            "unknown",
            "git\nstatus",
        ):
            await call(command=cmd, reject=True)
        for bad in (
            {"wait": 61},
            {"budget": 1},
            {"token_budget": False},
            {"timeout": 0},
            {"timeout": 43201},
            {"cwd": ".."},
            {"brief": 1},
            {"interactive": True},
            {"unexpected": 1},
            {"view": "search"},
            {"wait": -1},
        ):
            await call(command="git --version", reject=True, **bad)
        for op in ("send", "history", "reserve", "unknown"):
            await call("manage", op=op, reject=True)
        assert not (await call("manage", op="list"))["jobs"]
    async with server(tmp_path, allow="") as call:
        await call(command="git --version", reject=True)


async def test_output(tmp_path):
    (tmp_path / "test.py").write_text(
        "import os,sys\nassert 'CMDJET_TEST_PRIVATE' not in os.environ\n"
        "print('start')\nprint('password=hunter42')\nprint('ERROR: build 17')\n"
        "print('done',file=sys.stderr)\n"
    )
    async with server(tmp_path) as call:
        for topic in ("plan", "manage", "observe", "execute"):
            assert (await call("help", topic=topic))["type"] == "object"
        r = await call(command="python test.py", wait=5)
        assert r["exit"] == 0 and "hunter42" not in r["text"]
        assert "done" in r["text"]
        key = r["id"]
        for view, expected in [
            ("search", "ERROR: build 17"),
            ("errors", "ERROR: build 17"),
        ]:
            o = await call("observe", id=key, view=view, match="build")
            assert o["text"] == expected and o["matched"]
        await call("observe", id=key, after=r["total"] + 1, reject=True)
        rows = await asyncio.gather(*(call("observe", id=key) for _ in range(8)))
        assert all(x == r for x in rows)
        assert (await call("observe", id=key, after=r["next"]))["text"] == ""


async def test_flood(tmp_path):
    (tmp_path / "big.py").write_text(
        "import sys\nsys.stdout.buffer.write(b'x'*400000+b'END')"
    )
    async with server(tmp_path) as call:
        r = await call(command="python big.py", wait=10, budget=32)
        assert r["lost"] == 400003 - 262144 and len(r["text"]) == 32 and r["more"]
        assert (await call("observe", id=r["id"], after=400000))["text"] == "END"


async def test_lifecycle(tmp_path):
    (tmp_path / "sleep.py").write_text("import time\ntime.sleep(25)")
    async with server(tmp_path, limit=1) as call:
        job = await call(command="python sleep.py")
        await call(command="git --version", reject=True)
        done = await call("manage", op="cancel", id=job["id"])
        assert done["status"] == "cancelled"
        assert (await call(command="python sleep.py", timeout=1, wait=8))[
            "status"
        ] == "timed_out"
        assert (await call(command="git --version", brief=True, wait=5)).startswith(
            "git version"
        )


async def test_eviction_and_parallel_calls(tmp_path):
    async with server(tmp_path) as call:
        ids = []
        for _ in range(18):
            results = await asyncio.gather(
                *(call(command="git --version", wait=10) for _ in range(4))
            )
            assert all(
                r["status"] == "succeeded" and r["text"].startswith("git version")
                for r in results
            )
            ids.extend(r["id"] for r in results)
        assert len(set(ids)) == 72
        assert len((await call("manage", op="list"))["jobs"]) == 64
        await call("observe", id=ids[0], reject=True)


async def test_dependency_graph(tmp_path):
    (tmp_path / "fail.py").write_text("raise SystemExit(7)")
    async with server(tmp_path) as call:
        first = {"command": "git --version", "id": "a"}
        for bad in (
            [first, first],
            [],
            [dict(first, after=["a"])],
            [first, {"id": "b", "command": "denied"}],
            [dict(first, after=["unknown"])],
            [first] * 17,
        ):
            await call(steps=bad, reject=True)
        assert not (await call("manage", op="list"))["jobs"]
        plan = await call(
            steps=[
                first,
                {"id": "b", "command": "python fail.py", "after": ["a"]},
                {"id": "c", "command": "git --version", "after": ["b"]},
            ]
        )
        for _ in range(200):
            state = await call("manage", op="plan", id=plan["plan"])
            if state["finished"]:
                break
            await asyncio.sleep(0.02)
        assert [state["steps"][k]["status"] for k in "abc"] == [
            "succeeded",
            "failed",
            "skipped",
        ]


async def test_real_git_repository(tmp_path):
    repo = tmp_path / "nested project"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / "tracked.txt").write_text("hello")
    async with server(
        tmp_path, allow="git status --porcelain,git rev-parse HEAD"
    ) as call:
        ok = await call(
            command="git status --porcelain", cwd=repo.name, wait=10, brief=True
        )
        assert ok.strip() == "?? tracked.txt"
        failure = await call(command="git rev-parse HEAD", cwd=repo.name, wait=10)
        assert failure["status"] == "failed" and failure["exit"] != 0
        errors = await call("observe", id=failure["id"], view="errors")
        assert "fatal" in errors["text"].lower()


@pytest.mark.skipif(
    os.name == "nt", reason="Windows symlink creation requires privileges"
)
async def test_link_outside(tmp_path):
    (tmp_path / "link").symlink_to(tmp_path.parent, target_is_directory=True)
    async with server(tmp_path) as call:
        await call(command="git --version", cwd="link", reject=True)
        assert (await call("manage", op="list"))["jobs"] == []


async def test_stop_plan(tmp_path):
    (tmp_path / "slow.py").write_text("import time\ntime.sleep(25)")
    async with server(tmp_path) as call:
        plan = await call(
            steps=[
                {"command": "python slow.py", "id": "build"},
                {"command": "git --version", "id": "publish", "after": ["build"]},
            ]
        )
        await call("manage", op="stop_plan", id=plan["plan"])
        for _ in range(200):
            state = await call("manage", op="plan", id=plan["plan"])
            if state["finished"]:
                break
            await asyncio.sleep(0.02)
        assert state["finished"] and state["cancelled"]
        assert state["steps"]["publish"]["status"] == "skipped"


async def test_context_budget(tmp_path):
    (tmp_path / "output.py").write_text(
        "print('passing unit test'*10000)\nprint('ERROR: test_sentinel failed')"
    )
    async with server(tmp_path) as call:
        data = await call(
            command="python output.py", view="errors", token_budget=128, wait=10
        )
        assert data["text"] == "ERROR: test_sentinel failed"
        assert data["total"] > 160000 and data["next"] == data["total"]
        raw = await call("observe", id=data["id"], budget=1000, token_budget=48)
        assert raw["next"] == 48 and raw["more"]


@pytest.fixture
def bundle(tmp_path):
    import shutil

    suffix = ".exe" if os.name == "nt" else ""
    launcher = tmp_path / ("cmdjet" + suffix)
    shutil.copy2(EXE.with_name(launcher.name), launcher)
    fallback = shutil.which("cmdjet")
    assert fallback
    shutil.copy2(fallback, tmp_path / ("cmdjet-python" + suffix))
    return launcher


@pytest.mark.parametrize(
    ("flags", "runtime"),
    [
        (["--compact"], "rust"),
        (["--lite"], "rust"),
        ([], "python"),
        (["--compact", "--approval", "tty"], "python"),
        (["--compact", "--history", "logs"], "python"),
        (["--compact", "--allow-commands", "git log *"], "python"),
        (["--compact", "--transport", "http", "--auth-token", "x" * 32], "python"),
        (["--compact", "--allow-commands", "git --version"], "rust"),
        (["--compact", "--max-output-bytes", "150"], "python"),
    ],
)
def test_bundle_routes(bundle, flags, runtime):
    if "--history" in flags:
        flags = ["--compact", "--history", str(bundle.parent / "history")]
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("LTMCP_", "CMDJET_"))
    }
    report = json.loads(
        subprocess.check_output([bundle, *flags, "--doctor"], env=env, timeout=20)
    )
    assert report["runtime"] == runtime


@pytest.mark.parametrize("prefix", ["CMDJET_", "LTMCP_"])
def test_bundle_preserves_environment(bundle, prefix):
    env = dict(os.environ)
    env[prefix + "ROOT"] = str(bundle.parent)
    report = json.loads(
        subprocess.check_output([bundle, "--compact", "--doctor"], env=env)
    )
    assert report["runtime"] == "python"
    assert Path(report["root"]).samefile(bundle.parent)


async def test_leases_and_watch(tmp_path):
    async with server(tmp_path) as call:

        async def manage(op, **kw):
            return await call("manage", op=op, **kw)

        first = await manage("reserve", id="repo", seconds=60)
        assert len(first["token"]) == 32
        assert "repo" in (await manage("leases"))["resources"]
        for op in ("reserve", "release"):
            await manage(op, id="repo", value="wrong", reject=True)
        assert (await manage("reserve", id="repo", value=first["token"]))[
            "token"
        ] == first["token"]
        assert (await manage("release", id="repo", value=first["token"]))["released"]
        assert not (await manage("leases"))["resources"]
        await manage("watch", id="../outside", reject=True)
        assert (await manage("watch", id="abc"))["stamp"] == "missing"
        stamp = asyncio.create_task(manage("watch", id="abc", value="missing", wait=3))
        await asyncio.sleep(0.1)
        (tmp_path / "abc").write_bytes(b"new")
        result = await stamp
        assert result["changed"] and result["stamp"].endswith(":3")
        assert not (await manage("watch", id="abc", value=result["stamp"]))["changed"]


async def test_service_lifetime_and_resource(tmp_path):
    (tmp_path / "service.py").write_text(
        "import time\nprint('SERVING',flush=True)\ntime.sleep(25)"
    )
    async with server(tmp_path) as call:
        plan = await call(
            steps=[
                {
                    "id": "service",
                    "command": "python service.py",
                    "resource": "port",
                    "ready": "SERVING",
                },
                {"id": "check", "command": "git --version", "after": ["service"]},
            ],
            parallel=1,
        )
        for _ in range(200):
            result = await call("manage", op="plan", id=plan["plan"])
            if result["finished"]:
                break
            await asyncio.sleep(0.03)
        assert result["finished"]
        assert result["steps"]["service"]["status"] == "ready"
        assert result["steps"]["check"]["status"] == "succeeded"
        assert (await call("observe", id=result["steps"]["service"]["job"]))[
            "status"
        ] == "cancelled"


async def test_exclusive_steps(tmp_path):
    (tmp_path / "locked.py").write_text(
        "import time,os\nwith open('busy','x'):\n time.sleep(.1)\nos.remove('busy')"
    )
    async with server(tmp_path) as call:
        plan = await call(
            steps=[
                {"id": str(n), "command": "python locked.py", "resource": "repo"}
                for n in range(4)
            ]
        )
        for _ in range(300):
            result = await call("manage", op="plan", id=plan["plan"])
            if result["finished"]:
                break
            await asyncio.sleep(0.04)
        assert result["finished"]
        assert all(step["status"] == "succeeded" for step in result["steps"].values())


async def test_privacy_across_ring_eviction(tmp_path):
    (tmp_path / "private.py").write_text(
        "import time,sys\nprint('api_ke',end='',flush=True)\ntime.sleep(.1)\n"
        "print('y='+'sensitive-value'*30000)\nprint('clean')"
    )
    async with server(tmp_path) as call:
        r = await call(command="python private.py", wait=10)
        assert r["lost"] > 0 and set(r["text"]) == {"*"}
        tail = await call("observe", id=r["id"], after=r["total"] - 128)
        assert "sensitive" not in tail["text"] and tail["text"].strip().endswith(
            "clean"
        )
        assert (await call("manage", op="forget", id=r["id"]))["forgotten"]
        await call("observe", id=r["id"], reject=True)
        assert not (await call("manage", op="list"))["jobs"]


async def test_help_shapes(tmp_path):
    async with server(tmp_path) as call:
        for topic, key in [
            ("execute", "command"),
            ("observe", "id"),
            ("plan", "steps"),
            ("manage", "op"),
        ]:
            schema = await call("help", topic=topic)
            assert key in schema["required"] and key in schema["properties"]
            assert schema["additionalProperties"] is False


async def test_real_session_with_private_history(bundle, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    history = tmp_path / "data"
    (root / "example.py").write_text("print('ERROR password=fixture-private-value')\n")
    client_options = StdioServerParameters(
        command=str(bundle),
        args=[
            "--compact",
            "--history",
            str(history),
            "--history-excerpts",
            "--root",
            str(root),
            "--allow-commands",
            "python example.py",
        ],
    )
    async with (
        asyncio.timeout(30),
        stdio_client(client_options) as streams,
        ClientSession(*streams) as client,
    ):
        await client.initialize()
        job = await client.call_tool(
            "terminal_execute",
            {"request": {"command": "python example.py", "wait": 10}},
        )
        assert not job.is_error and "fixture-private-value" not in str(job.content)
        result = await client.call_tool(
            "terminal_manage", {"request": {"op": "history"}}
        )
        assert not result.is_error
        assert json.loads(result.content[0].text)["runs"][0]["status"] == "succeeded"
        assert "fixture-private-value" not in str(result.content)
    (db,) = history.glob("*.sqlite")
    assert b"fixture-private-value" not in db.read_bytes()


async def test_wait_for_match(tmp_path):
    (tmp_path / "emit.py").write_text(
        "import time\nprint('boot',flush=True)\ntime.sleep(.4)\nprint('READY')"
    )
    async with server(tmp_path) as call:
        job = await call(command="python emit.py")
        result = await call(
            "observe", id=job["id"], view="status", match="READY", wait=5
        )
        assert result["matched"] and result["next"] == 0


@pytest.mark.skipif(os.name == "nt", reason="Unix npm and Homebrew symlinks")
def test_bundle_nested_symlink(bundle, tmp_path):
    links = tmp_path / "links"
    links.mkdir()
    npm = links / "cmdjet-native"
    npm.symlink_to(bundle)
    brew = links / "cmdjet"
    brew.symlink_to(npm)
    for path in [npm, brew]:
        report = json.loads(
            subprocess.check_output(
                [path, "--compact", "--approval", "none", "--doctor"], timeout=15
            )
        )
        assert report["runtime"] == "python"
