"""Regression, scheduler and real MCP transport checks for 2.x."""

import asyncio
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import ValidationError

from cmdjet.compact import Execute
from cmdjet.config import ConfigError, ServerConfig
from cmdjet.history import History
from cmdjet.jobs import MAX_CAPTURE_BYTES, Job, JobManager
from cmdjet.leases import Leases
from cmdjet.output import diagnostics, observe, scrub, summarize
from cmdjet.policy import Policy, PolicyError
from cmdjet.workflows import Plan, Scheduler


def fake():
    return Job("a", "echo hello", ".", 10)


def setup(tmp_path, capacity=3):
    p = Policy(
        tmp_path,
        allowed_commands=frozenset(
            {
                "echo",
                "sleep",
                "false",
                "printf",
                "cat",
                "env",
                "python3",
                "missing-test-bin",
            }
        ),
    )
    m = JobManager(capacity)
    return p, m, Scheduler(m, p, capacity)


def finish(s, k):
    for _ in range(400):
        result = s.status(k)
        if result["finished"]:
            return result["steps"]
        time.sleep(0.01)
    pytest.fail("hung workflow")


@pytest.mark.parametrize("budget", [32, 33, 40, 51, 63, 256, 4096])
def test_unicode_cursor(budget):
    job = fake()
    text = "👩🏽‍💻δ測試\n" * 150
    job.append(text.encode())
    after = 0
    parts = []
    while True:
        r = observe(job, after, budget)
        assert len(r["text"].encode()) <= budget
        parts.append(r["text"])
        assert r["next"] > after
        after = r["next"]
        if not r["more"]:
            break
    assert "".join(parts) == text
    assert observe(job, after)["text"] == ""
    assert observe(job, 0, budget)["text"] == parts[0]


def test_gaps_and_split_writes():
    j = fake()
    j.append(b"x" * (MAX_CAPTURE_BYTES + 123))
    assert observe(j, budget=32)["lost"] == 123
    end = j._total
    j.append(b"\xe2")
    assert observe(j, end)["next"] == end
    j.append(b"\x82\xac")
    assert observe(j, end)["text"] == "€"


@pytest.mark.parametrize(
    "kw",
    [
        dict(budget=0),
        dict(wait=61),
        dict(after=-1),
        dict(after=1),
        dict(view="shell"),
        dict(view="search"),
        dict(match="x" * 257),
    ],
)
def test_bad_cursor(kw):
    with pytest.raises(PolicyError):
        observe(fake(), **kw)


@pytest.mark.parametrize(
    "value",
    [
        "password=abc",
        "token: abc",
        "Authorization: Bearer abc",
        "API_KEY=abc",
        "bearer abc",
    ],
)
def test_scrub(value):
    assert "abc" not in scrub(value)


@pytest.mark.parametrize(
    "line",
    [
        "FAILED tests/x.py::test_one - assert False",
        "FAIL tests/one.test.js",
        "error[E0200]: unknown",
        "--- FAIL: TestX",
        "file.ts(3,2): error TS1000",
        "npm ERRor install",
        "warning: no output",
        "panic: closed",
    ],
)
def test_keep_diagnostics(line):
    assert line.split(" - ")[0] in summarize(line + "\n" + line + "\n45 passed")
    assert list(diagnostics(line + "\n" + line).values()) == [2]


def test_summary_and_search():
    j = fake()
    j.append(b"hello\nFAILED test_a\nFAILED test_b\n1 passed\n")
    assert observe(j, view="errors")["text"] == "FAILED test_a\nFAILED test_b"
    assert observe(j, view="search", match="test_b")["text"] == "FAILED test_b"
    assert observe(j, view="summary", budget=32)["truncated"]
    assert not diagnostics("0 errors\n0 failed")
    assert "text" not in observe(j, view="status")


def test_waiter_does_not_miss_event():
    job = fake()
    with ThreadPoolExecutor() as pool:
        future = pool.submit(observe, job, wait=2, match="ready")
        job.append(b"rea")
        job.append(b"dy")
        assert future.result(timeout=1)["matched"]


def test_quota_environment_and_reuse(tmp_path, monkeypatch):
    p, m, _ = setup(tmp_path, 1)
    j = m.start(p, "sleep 5", "", 10, None, None)
    with pytest.raises(PolicyError):
        m.start(p, "echo later", "", 1, None, None)
    m.cancel(j.id)
    assert j.complete.wait(2)
    monkeypatch.setenv("CMDJET_AUTH_TOKEN", "should-stay-private")
    j = m.start(p, "env", "", 5, None, None)
    assert j.complete.wait(2)
    assert "should-stay-private" not in observe(j)["text"]
    m.shutdown()
    with pytest.raises(PolicyError):
        m.start(p, "echo nope", "", 1, None, None)


def test_flood_and_final_drain(tmp_path):
    p, m, _ = setup(tmp_path)
    (tmp_path / "log").write_bytes(b"z" * 500000 + b"last")
    for _ in range(12):
        j = m.start(p, "cat log", "", 10, None, None)
        assert j.complete.wait(2)
        assert j.output_tail(4) == ("last", 4, 500004)


@pytest.mark.parametrize(
    "step",
    [
        {"id": "a", "command": "echo duplicate"},
        {"id": "b", "command": "echo hello", "after": ["gone"]},
        {"id": "b", "command": "echo bad", "after": ["b"]},
        {"id": "b", "command": "unlisted"},
        {"id": "b", "command": "cat ../outside"},
        {"id": "b", "command": "echo hello", "cwd": "../bad"},
        {"id": "b", "command": "echo x | cat"},
        {"id": "b", "command": "echo hi", "typo": True},
    ],
)
def test_atomic_preflight(tmp_path, step):
    _, m, s = setup(tmp_path)
    with pytest.raises((PolicyError, ValidationError)):
        s.start(Plan(steps=[dict(id="a", command="echo hi"), step]))
    assert not m.list()


def test_dependency_failure_and_parallel(tmp_path):
    _, m, s = setup(tmp_path)
    plan = Plan(
        steps=[
            dict(id="a", command="sleep 0.3"),
            dict(id="b", command="sleep 0.3"),
            dict(id="c", command="false", after=["a", "b"]),
            dict(id="d", command="echo nope", after=["c"]),
        ]
    )
    result = finish(s, s.start(plan)["plan"])
    assert [v["status"] for v in result.values()] == [
        "succeeded",
        "succeeded",
        "failed",
        "skipped",
    ]
    a, b = (m.get(result[k]["job"]) for k in ("a", "b"))
    assert max(a.started_at, b.started_at) < min(a.ended_at, b.ended_at)


def test_service_and_resource(tmp_path):
    _, m, s = setup(tmp_path)
    (tmp_path / "serve.py").write_text(
        "import time\nprint('ready',flush=True)\ntime.sleep(10)"
    )
    steps = [
        dict(id="service", command="python3 serve.py", ready="ready"),
        dict(id="client", command="echo okay", after=["service"]),
    ]
    rows = finish(s, s.start(Plan(steps=steps))["plan"])
    assert rows["client"]["status"] == "succeeded"
    assert m.wait(rows["service"]["job"], 1).status == "cancelled"
    steps = [dict(id=i, command="sleep 0.1", resource="db") for i in "xy"]
    rows = finish(s, s.start(Plan(steps=steps))["plan"])
    assert m.get(rows["x"]["job"]).ended_at <= m.get(rows["y"]["job"]).started_at


def test_plan_cancel(tmp_path):
    _, _, s = setup(tmp_path)
    k = s.start(Plan(steps=[dict(id="x", command="sleep 20")]))["plan"]
    s.status(k, True)
    assert finish(s, k)["x"]["status"] in {"cancelled", "skipped"}


def test_leases():
    store = Leases()
    key = store.handle("reserve", "db", "", 4)["token"]
    assert key not in str(store.handle("leases", "", "", 4))
    with pytest.raises(PolicyError):
        store.handle("release", "db", "invalid", 3)
    assert store.handle("release", "db", key, 4)["released"]


def test_history_comparison(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    history = History(root, tmp_path / "state", excerpts=True)
    for i, t in enumerate(
        ["FAILED a\nFAILED b", "FAILED b\nFAILED c", "no classification"]
    ):
        j = fake()
        j.id = str(i)
        j.status = "failed"
        j.ended_at = i + 1
        j.append(t.encode())
        history.save(j)
    assert History(root, tmp_path / "state", excerpts=True).compare("1", "0") == dict(
        new=["FAILED c"], existing=["FAILED b"], resolved=["FAILED a"]
    )
    with pytest.raises(PolicyError):
        history.compare("2", "0")
    with pytest.raises(PolicyError):
        History(root, root)
    assert history.recent("FAILED c")[0]["id"] == "1"


@pytest.mark.parametrize(
    "kw", [dict(pty=True, transport="http"), dict(max_jobs=0), dict(max_jobs=33)]
)
def test_config_guards(tmp_path, kw):
    with pytest.raises(ConfigError):
        ServerConfig(Policy(tmp_path), **kw).validate()


@pytest.mark.parametrize(
    "kw",
    [
        dict(command=""),
        dict(command="cat", wait=61),
        dict(command="echo", budget=31),
        dict(command="echo", timeout=99999),
        dict(command="echo", cwd=1),
    ],
)
def test_input_contract(kw):
    with pytest.raises(ValidationError):
        Execute(**kw)


async def test_real_stdio(tmp_path):
    params = StdioServerParameters(
        command=sys.executable,
        args=[
            "-m",
            "cmdjet",
            "--root",
            str(tmp_path),
            "--compact",
            "--history",
            str(tmp_path.parent / (tmp_path.name + "-history")),
        ],
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as client,
    ):
        await client.initialize()
        assert {t.name for t in (await client.list_tools()).tools} == {
            "terminal_" + x for x in ("execute", "observe", "manage", "help")
        }

        async def call(tool, **arg):
            r = await client.call_tool("terminal_" + tool, {"request": arg})
            assert not r.is_error
            return json.loads(r.content[0].text)

        r = await call("execute", command="echo hello", wait=2)
        assert r["text"].strip() == "hello" and r["exit"] == 0
        assert (await call("observe", id=r["id"], after=r["next"]))["text"] == ""
        assert (await call("manage", op="history"))["runs"][0]["id"] == r["id"]
        assert (
            await client.call_tool(
                "terminal_execute", {"request": {"command": "cat", "interactive": True}}
            )
        ).is_error
        assert (await client.call_tool("terminal_help", {"topic": "plan"})).content
        first = await call("manage", op="watch", id="new.txt")
        assert first["stamp"] == "missing"
        (tmp_path / "new.txt").write_text("one")
        change = await call("manage", op="watch", id="new.txt", value=first["stamp"])
        assert change["changed"]
        assert not (
            await call("manage", op="watch", id="new.txt", value=change["stamp"])
        )["changed"]
        brief = await client.call_tool(
            "terminal_execute",
            {"request": {"command": "echo hello", "wait": 3, "brief": True}},
        )
        assert brief.content[0].text.strip() == "hello"
        plan = await call("execute", steps=[{"id": "one", "command": "echo 1"}])
        for _ in range(50):
            status = await call("manage", op="plan", id=plan["plan"])
            if status["finished"]:
                break
            await asyncio.sleep(0.02)
        assert status["steps"]["one"]["status"] == "succeeded"


@pytest.mark.skipif(os.name != "posix", reason="PTY")
def test_interactive(tmp_path):
    p, m, _ = setup(tmp_path)
    j = m.start(p, "cat", "", 8, None, None, interactive=True)
    try:
        assert m.send(j.id, "ping\n") == 5
        assert observe(j, match="ping", wait=2)["matched"]
    finally:
        m.cancel(j.id)
    assert j.complete.wait(2)


@pytest.mark.parametrize("filename", ["before.json", "results.json"])
def test_benchmark_matrix(filename):
    from itertools import product
    from pathlib import Path

    data = json.loads((Path(__file__).parents[1] / "bench" / filename).read_text())
    rows = data["rows"]
    expected = set(
        product(
            data["startup"],
            data["projects"],
            ["revision", "tests", "verbose"],
            range(1, 7),
        )
    )
    assert len(rows) == len(expected) == 324
    assert {
        (r["client"], r["project"], r["task"], r["round"]) for r in rows
    } == expected
    for row in rows:
        assert row["ms"] > 0 and row["tokens"] >= 0
        assert not row["correct"] or row["ok"]


def test_revision(tmp_path):
    from cmdjet.history import revision

    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    branch = git / "refs/heads/main"
    branch.parent.mkdir(parents=True)
    branch.write_text("a" * 40 + "\n")
    assert revision(tmp_path) == "a" * 40
    (git / "HEAD").write_text("b" * 40 + "\n")
    assert revision(tmp_path) == "b" * 40


def test_history_private_by_default(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    private = tmp_path / "private"
    hist = History(root, private)
    for i in range(103):
        j = fake()
        j.id = str(i)
        j.status = "failed"
        j.ended_at = i + 1
        j.append(b"ERROR confidential-client-name")
        hist.save(j)
    assert b"confidential-client-name" not in hist.path.read_bytes()
    assert len(hist.recent()[0]["failures"][0]) == 64
    assert len(hist.compare("102", "101")["existing"]) == 1
    with pytest.raises(PolicyError):
        hist.compare("102", "0")
    assert History(root, private, excerpts=True).recent() == []
    hist.path.chmod(0o644)
    with pytest.raises(PolicyError):
        History(root, private)
    hist.path.unlink()
    hist.path.symlink_to(root / "dont-create")
    with pytest.raises(PolicyError):
        History(root, private)
    assert not (root / "dont-create").exists()
    private.chmod(0o755)
    with pytest.raises(PolicyError):
        History(root, private)


def test_job_recovery(tmp_path, monkeypatch):
    from cmdjet import jobs

    p, m, _ = setup(tmp_path, 1)
    (tmp_path / "file").touch()
    for cmd, cwd in [("/bin/echo", ""), ("echo", "file"), ("missing-test-bin", "")]:
        with pytest.raises(PolicyError):
            m.start(p, cmd, cwd, 1, None, None, interactive=True)
    monkeypatch.setattr(jobs, "MAX_JOBS", 2)
    for _ in range(4):
        j = m.start(p, "echo OK", "", 1, None, None)
        assert j.complete.wait(3)
    assert len(m.list()) == 2
    for key in (j.id, "invalid"):
        with pytest.raises(PolicyError):
            m.send(key, "x")
    j = m.start(p, "sleep 10", "", 20, None, None)
    m.shutdown()
    assert j.complete.wait(3) and j.status == "cancelled"


def test_history_failure_releases_slot(tmp_path, monkeypatch):
    p, m, _ = setup(tmp_path, 1)
    m.history = History(tmp_path, tmp_path.parent / (tmp_path.name + "-db"))

    def fail(job):
        raise OSError("storage unavailable")

    monkeypatch.setattr(m.history, "save", fail)
    for _ in range(2):
        j = m.start(p, "echo OK", "", 1, None, None)
        assert j.complete.wait(3) and j.history_error and j.status == "succeeded"


def test_pipe_held_by_descendant(tmp_path):
    p, m, _ = setup(tmp_path)
    (tmp_path / "child.py").write_text(
        "import subprocess\nsubprocess.Popen(['sleep','8'])"
    )
    j = m.start(p, "python3 child.py", "", 5, None, None)
    assert j.complete.wait(4) and j.incomplete


@pytest.mark.parametrize(
    "params",
    [
        {"history_excerpts": True},
        {"transport": "http", "policy": None},
        {"mcp_path": "relative"},
        {"approval_mode": "file"},
        {"approval_mode": "bad"},
    ],
)
def test_bad_settings(tmp_path, params):
    kwargs = dict(params)
    unrestricted = "policy" in kwargs
    kwargs["policy"] = Policy(tmp_path, allow_all_commands=unrestricted)
    with pytest.raises(ConfigError):
        ServerConfig(**kwargs).validate()


def test_regression_trials():
    from itertools import product
    from pathlib import Path

    data = json.loads(
        (Path(__file__).parents[1] / "bench/regressions.json").read_text()
    )
    rows = data["rows"]
    expected = set(
        product(
            [
                "Terminal 2",
                "Shell",
                "Forge",
                "Desktop Commander",
                "Context Mode",
                "RTK",
            ],
            ["flask", "jinja", "hiredis"],
            range(1, 7),
        )
    )
    assert len(rows) == 108
    assert {(r["client"], r["project"], r["round"]) for r in rows} == expected
    for r in rows:
        assert r["correct"] == (r["location"] and r["cause"])
        assert r["ms"] > 0 and r["tokens"] >= 0
        assert not r["correct"] or r["answered"]


@pytest.mark.parametrize(
    ("log", "location", "cause"),
    [
        (
            "E   ValueError: invalid literal for int() with base 10\n"
            "FAILED tests/test_basic.py::test_run_from_config\n1 failed, 132 passed",
            "test_run_from_config",
            "invalid literal for int",
        ),
        (
            "E   jinja2.exceptions.UndefinedError: 'a' is undefined\n"
            "FAILED tests/test_regression.py::"
            "test_load_parameter_when_set_in_all_if_branches",
            "test_load_parameter_when_set_in_all_if_branches",
            "'a' is undefined",
        ),
        (
            "./ffc.h:3257:23: error: static function used in inline function "
            "[-Werror,-Wstatic-in-inline]\nmake: *** [read.o] Error 1",
            "ffc.h:3257",
            "static-in-inline",
        ),
    ],
)
def test_failure_evidence_survives_long_logs(log, location, cause):
    job = fake()
    job.append(b"successful step\n" * 25000)
    job.append(log.encode())
    job.status = "failed"
    job.returncode = 1
    for view in ("summary", "errors"):
        result = observe(job, view=view, budget=512)
        assert location in result["text"] and cause in result["text"]
        assert result["exit"] == 1 and result["status"] == "failed"
        assert len(result["text"].encode()) <= 512


def test_concurrent_cursor_consumers():
    job = fake()
    text = "start 現在 🚀\n" * 800
    job.append(text.encode())

    def read(budget):
        offset = 0
        chunks = []
        while True:
            response = observe(job, after=offset, budget=budget)
            assert not response["lost"] and response["next"] > offset
            chunks.append(response["text"])
            offset = response["next"]
            if not response["more"]:
                return "".join(chunks)

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(read, [32, 33, 45, 63, 65, 121, 512, 4096])) == [text] * 8


@pytest.mark.parametrize(
    "label", ["token=", "API_KEY: ", "Authorization: Bearer ", '"password":"']
)
def test_capture_masks_before_storage(label):
    payload = (label + "masked-example\nnormal").encode()
    for i in range(len(payload)):
        job = fake()
        job.append(payload[:i])
        job.append(payload[i:])
        assert b"masked-example" not in job._buf
        assert len(job._buf) == len(payload)
        assert job._buf.endswith(b"normal")
