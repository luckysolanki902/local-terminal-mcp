# Terminal task benchmark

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
git clone https://github.com/luckysolanki902/local-terminal-mcp.git ltm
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
