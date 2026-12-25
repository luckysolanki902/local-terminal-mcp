# CmdJet terminal benchmarks

The original measurements and harness use the label “Terminal 2” for CmdJet 2.0. The recorded data is unchanged.

[Scored run](results.json) · [Earlier timed-wait implementation](before.json) · [Runner](run.py)

This is a maintainer-run comparison on macOS arm64, Python 3.13.13,
Node 24.22.2, MCP SDK 2.4.1 and tiktoken 0.14.0. Each run has six rotating
orders × six clients × three checkouts × three tasks. Startup and initial
compact JSON tool listing are recorded separately. Warm latency starts before
calling the adapter and ends when it returns. No warm outliers were removed.
The shell and RTK launch per call. Forge uses the package's stdio server via
[an adapter](forge.mjs), without a dashboard. Desktop Commander uses
start_process, Context Mode uses ctx_execute, Terminal uses brief summary,
and RTK wraps each command. No extra filtering code was supplied to competitors.

Each checkout supplies a short Git revision, quiet pytest and verbose pytest.
Click tests/test_arguments.py expects 42 passes, ItsDangerous
tests/test_itsdangerous/test_signer.py expects 17 and the old terminal server
tests/test_policy.py expects 31. Project SHAs are in each data file. We score
the expected phrase or short hash in the reply, with word boundaries. Tool OK
requires no MCP error or timeout and a successful exit when the adapter exposes
one. A competing tool can report successful transport even if its command fails.
There is no LLM judge. A matching count alone cannot establish completeness.

All six returned 54/54 expected answers on the second run. Terminal used 366
reply tokens across 54 calls, RTK 564 and the shell 16,866. Initial tool list
tokens were 207 for Terminal, 1,757 for Context Mode, 4,326 for Forge and
10,285 for Desktop Commander. Compact mode defers detailed validation schemas
to terminal_help. Text tokens exclude those follow-up requests, envelopes,
tool inputs, reasoning, cached context and billing. A summary sacrifices detail.
Verbose Terminal median fell from 353.44 to 303.03 ms after replacing timed
process waits, while shell median also fell from 315.43 to 303.78 ms. The
largest Terminal verbose call took 530.2 ms. Treat small rankings as noise.
These are passing Python workloads on one machine. There are no cross-platform,
failure-diagnosis, interactive performance or production reliability claims.

## Reproduce

To read the measurements, install this checkout with MCP 2.4.1 and tiktoken
0.14.0 and run `python bench/run.py bench/results.json`.

For live trials use a disposable VM without credentials. The pinned comparison
packages have known advisories. Do not run them in the product environment.
Use Node 24 and a verified RTK 1.4.0 binary for your architecture.

```sh
repo="$PWD"
lab=$(mktemp -d)
uv venv "$lab/runner" --python 3.13
uv pip install --python "$lab/runner/bin/python" "$repo" mcp==2.4.1 tiktoken==0.14.0
cp bench/package*.json bench/forge.mjs "$lab/"
cp "$(command -v rtk)" "$lab/rtk"
cd "$lab"
git clone https://github.com/pallets/click.git click
git clone https://github.com/pallets/itsdangerous.git itsdangerous
git clone https://github.com/luckysolanki902/cmdjet.git ltm
for project in click itsdangerous ltm; do
  git -C "$project" checkout --detach "$(node -p "require('$repo/bench/results.json').projects['$project']")"
done
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -e './ltm[dev]' -e ./click -e ./itsdangerous pytest==9.2.0 pytest-asyncio==1.5.0
npm ci --ignore-scripts
if [ "$(uname -sm)" = "Darwin arm64" ]; then
  chmod u+x node_modules/node-pty/prebuilds/darwin-arm64/spawn-helper
fi
ROUNDS=6 runner/bin/python "$repo/bench/run.py"
```

Results are written in the lab. Compare raw rows and report any misses.
CI checks both stored matrices for missing and duplicate trials. It does
not download competitor tools or gate on shared runner timing.

## Historical failures

[108 per-call measurements](regressions.json) · [Scoring harness](regressions.py) · [Setup and fixed controls](prepare-regressions.sh)

These are upstream regressions on larger suites and a native build. We took
each parent revision and used the regression tests from the fix. The native
case uses the unmodified parent. Applying the upstream source changes produced
133 passing Flask tests, 54 passing Jinja tests and a successful static library
build. The negative cases produced one failure per suite and a compiler error.

- [Flask IPv6 parsing](https://github.com/pallets/flask/commit/7203feabf723edae0286ae5dc64fec8ac4c91735) requires the test name and the invalid integer diagnostic.
- [Jinja variable tracking](https://github.com/pallets/jinja/commit/66587ce989e5a478e0bb165371fa2b9d42b7040f) requires the regression test name and the undefined variable message.
- [Hiredis with Apple Clang](https://github.com/redis/hiredis/commit/013a4835170059a3370109f8a898be6519e2624e) requires ffc.h line 3257 and static-in-inline. Each call forces a rebuild.

Each cell shows median milliseconds / reply tokens for six rotations. The
machine was under variable load during these runs, including other tests.
Do not generalize the timing order. All 108 responses contained both
required strings. This checks diagnostic preservation. It cannot establish
that an agent would infer a fix. An expected nonzero exit is recorded
separately from an empty response or transport exception. Adapter status
has different semantics across clients.

| Client | Flask | Jinja | Hiredis | Answered | Both markers |
|---|---:|---:|---:|---:|---:|
| Terminal 2 | 1308.7 / 154 | 941 / 101 | 1758.3 / 97 | 18/18 | 18/18 |
| Shell | 1917.8 / 1553 | 630.2 / 473 | 1940.7 / 499 | 18/18 | 18/18 |
| RTK | 1363.9 / 113.5 | 859.6 / 108 | 2309.7 / 499 | 18/18 | 18/18 |
| Desktop Commander | 1334 / 1578.5 | 869.4 / 496 | 2558.8 / 524 | 18/18 | 18/18 |
| Forge | 1109.4 / 1933 | 946.5 / 649 | 3137.5 / 562.5 | 18/18 | 18/18 |
| Context Mode | 2013.8 / 1562 | 981.6 / 482 | 2379.4 / 508 | 18/18 | 18/18 |

From the lab above on macOS arm64 with Apple Clang installed, run the
following after the passing benchmarks. Use a fresh lab for a second setup.

```sh
sh "$repo/bench/prepare-regressions.sh"
ROUNDS=6 runner/bin/python "$repo/bench/regressions.py"
runner/bin/python "$repo/bench/regressions.py" regressions.json
```

## Paired Git latency

Run `python bench/latency.py` from this checkout with the package installed.
Each CI matrix job alternates direct Git and MCP execution order, checks
100 successful revisions and 100 missing references, and verifies eviction
of the oldest 100 jobs. It logs raw timings and adds medians and nearest-rank
p95 to the workflow summary. Exit and output differences fail CI. Timing
is reported without a fixed threshold because runner contention varies.

[Local macOS arm64 samples](git-latency.json) use Python 3.13 and the
revision recorded in the file. This probe uses raw structured results.
It includes transport and JSON processing and excludes startup from warm
samples. The shell baseline here invokes Git directly.

| Task | Direct median / p95 ms | MCP median / p95 ms |
|---|---:|---:|
| Revision | 10.72 / 14.12 | 19.41 / 22.16 |
| Missing reference | 10.86 / 13.88 | 19.42 / 26.19 |
