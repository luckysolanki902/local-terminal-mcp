# CmdJet

**Run parallel terminal jobs from your AI agent. Read only what changed.**

Start a build, run independent checks together and follow the failing step without sending the entire log back to the model. CmdJet exposes four tools in compact mode and runs locally over MCP.

**CmdJet 2.2** brings the four compact tools to a standalone Rust executable under 700 KB. Across five platforms, median time to MCP initialization fell from 138–413 ms with 2.1 Lite to **1.46–15.57 ms** with Rust. [See the measurements](#startup-and-download-size).

[Install](#install) · [Benchmarks](https://github.com/luckysolanki902/cmdjet/blob/main/bench/README.md) · [Security](https://github.com/luckysolanki902/cmdjet/blob/main/SECURITY.md) · [Releases](https://github.com/luckysolanki902/cmdjet/releases) · [Glama listing under the former name](https://glama.ai/mcp/servers/luckysolanki902/local-terminal-mcp)

## Install

Choose one method. The npm package and full directory bundles include both Rust and Python. Your project tools such as Git, Node and pytest still need to be available on PATH.

| Method | Check your installation |
|---|---|
| npm with Node 18+ | `npx -y cmdjet@2.2.0 --version` |
| Python 3.11+ with uv | `uvx --python 3.13 cmdjet@2.2.0 --version` |
| pipx | `pipx install cmdjet==2.2.0` |
| Homebrew | `brew install luckysolanki902/tap/cmdjet` |
| GitHub Releases | [Standalone downloads, SHA256SUMS and startup measurements](https://github.com/luckysolanki902/cmdjet/releases/tag/v2.2.0) |
| Container | `docker pull ghcr.io/luckysolanki902/cmdjet:2.2.0` |

npm packages target macOS and glibc Linux on x64 and ARM64. npm installs the matching runtime as an optional dependency, so keep optional dependencies enabled. Native builds omit optional image downscaling. Install `cmdjet[images]==2.2.0` with Python for that feature. The macOS downloads are not notarized.

### Choose a runtime

- **For everyday use**, run `cmdjet --compact` via npm, Homebrew or the extracted full directory bundle. Basic sessions start in Rust. The launcher selects Python for approvals, history, PTYs, HTTP, advanced options or CmdJet environment settings. Add `--doctor` to check your configuration.
- **For the smallest install**, download `cmdjet-native` for your platform. No Python or Node required. Set an explicit command allowlist. See the [runtime guide](https://github.com/luckysolanki902/cmdjet/blob/main/native/README.md) for examples, parser limits and retention.
- **For Python integrations**, PyPI, the container and the original full and Lite single-file downloads use Python. Run `python -m cmdjet --lite` for the compact stdio server.

**Windows x64** builds include `cmdjet-win32-x64.exe` and
`cmdjet-lite-win32-x64.exe`. To use the faster installed runtime,
extract the corresponding `.tar.gz` into a new directory and keep the
`bin` folder intact. In PowerShell, verify the archive with
`Get-FileHash .\cmdjet-win32-x64.tar.gz -Algorithm SHA256`
against SHA256SUMS, then run `.\bin\cmdjet.exe --compact --doctor`.
Allow native executables such as `git` on PATH. Windows batch files,
shell built-ins and PTY sessions are unsupported. Windows builds are unsigned.

### Connect an MCP client

Change `/absolute/project` to a trusted project directory. Start with a narrow allowlist. The example below permits Git and pytest, both of which can execute project code.

```json
{
  "mcpServers": {
    "cmdjet": {
      "command": "npx",
      "args": ["-y", "cmdjet@2.2.0", "--compact", "--root", "/absolute/project", "--allow-commands", "git,pytest"]
    }
  }
}
```

For Python, use `uvx` as the command and replace the first two arguments with `"--python", "3.13", "cmdjet@2.2.0"`. For an installed CLI use `cmdjet` and begin the arguments at `--compact`. Verify the root with `cmdjet --compact --root "$PWD" --doctor`.

**Programs run with your account's privileges.** Use a disposable checkout without credentials. For a read-only container with networking disabled, see [the isolation script](https://github.com/luckysolanki902/cmdjet/blob/main/examples/isolated.sh). The image includes Git and ripgrep.

Upgrading from local-terminal-mcp? The previous CLI and LTMCP_ variables are supported by the Python package. CMDJET_ settings take precedence.

<!-- mcp-name: io.github.luckysolanki902/cmdjet -->

## Startup and download size

On Apple Silicon, the median time from launching CmdJet to finishing a verified command dropped from **144.45 ms to 7.93 ms**. That includes MCP initialization and discovery of all four tools.

[Native job results](https://github.com/luckysolanki902/cmdjet/actions/runs/51888951683) compare the standalone Rust executable with the installed [2.1.0 Lite bundle](https://github.com/luckysolanki902/cmdjet/releases/tag/v2.1.0). Each runner alternated launch order across 21 pairs. Startup includes creation of a new process and MCP initialization. The final time includes tool discovery and a verified command. Windows runs git --version. Unix runs echo verified. Times are milliseconds.

| Runner | 2.1 median | Rust median | Rust first | Rust p95 | Rust through command, median | Rust bytes |
|---|---:|---:|---:|---:|---:|---:|
| darwin-arm64 | 138.30 | 4.30 | 13.99 | 9.25 | 7.93 | 620,432 |
| darwin-x64 | 412.71 | 14.36 | 17.70 | 47.04 | 24.58 | 627,832 |
| linux-arm64 | 159.13 | 1.56 | 1.85 | 1.85 | 5.43 | 660,568 |
| linux-x64 | 181.94 | 1.46 | 1.68 | 1.68 | 5.29 | 675,712 |
| win32-x64 | 227.68 | 15.57 | 19.34 | 17.08 | 47.17 | 620,032 |

102 of 105 Rust launches initialized in under 30 ms. Three Intel Mac launches took 39.76, 47.04 and 100.94 ms. Every platform met the median target. Windows took 47.17 ms at the median through the first Git command.

These timings exclude installation, downloads and model latency. File caches are left intact. Results come from one runner per target. Platform verification can add delay on a newly downloaded binary. An earlier local prototype took 307 ms on its first measured launch.

The size column measures just the Rust executable. The full bundle includes Python. npm launcher overhead is outside this comparison.

[Raw samples](https://github.com/luckysolanki902/cmdjet/blob/main/bench/native-2.2.json) · [Reproduce the benchmark](https://github.com/luckysolanki902/cmdjet/blob/main/.github/workflows/native.yml)

## Give the agent a plan

Send this to `terminal_execute`. The first two checks can overlap. The last runs only after both pass.

```json
{"request":{"parallel":2,"steps":[
  {"id":"revision","command":"git rev-parse --short HEAD"},
  {"id":"unit","command":"pytest -q tests/test_policy.py"},
  {"id":"integration","command":"pytest -q tests/test_http_v2.py","after":["unit","revision"]}
]}}
```

| Tool | Example arguments | Result |
|---|---|---|
| terminal_execute | `{"request":{"command":"pytest -v","view":"summary","wait":10,"brief":true}}` | Short text on complete success, structured job metadata otherwise |
| terminal_manage | `{"request":{"op":"plan","id":"PLAN_ID"}}` | Per-step status and job IDs |
| terminal_observe | `{"request":{"id":"JOB_ID","after":0,"view":"errors","budget":2048}}` | Diagnostics with a cursor for the next read |
| terminal_help | `{"topic":"plan"}` | Detailed schema on demand |

- **Read incrementally.** Pass back `next` as `after`. Use raw mode for detail and check `lost`, `more`, `incomplete` and `truncated`. Filtered views advance over scanned data. Revisit `raw_after` for context. The rolling log holds about 2 MB per job. Summary and error detection are heuristic. Both budget fields cap text bytes, excluding metadata. The token budget uses a conservative byte bound.
- **Coordinate work.** Plans support 16 steps, up to eight parallel workers, named exclusive resources and literal readiness strings. Ready services occupy job slots until they exit or the plan cleans up. Leave spare capacity. Readiness records a moment, not continued health. Use `stop_plan` to cancel. Plans require static authorization. [Webpilot example](https://github.com/luckysolanki902/cmdjet/blob/main/examples/webpilot.json) requires npm, node and [docs-check.json](https://github.com/luckysolanki902/cmdjet/blob/main/examples/docs-check.json) in the project root.
- **Follow changes.** Observe with `match` and `wait` for a log message. Manage with `watch` using a relative path as id and the previous stamp as value. Use `reserve`, `leases` and `release` for advisory coordination on one server. Return the reservation token as value. For separate edits use [a Git worktree](https://github.com/luckysolanki902/cmdjet/blob/main/examples/agent-worktree.sh).
- **Keep context.** Set `--history /private/external/directory` for up to 100 completed jobs per project and mode. Use a private directory (0700). Comparisons show diagnostic fingerprints by default. Add `--history-excerpts` only if retaining potentially sensitive lines is acceptable. Manage with `history`, then `compare` using the current ID and baseline ID as value. Comparisons require matching commands and directories. Git revisions are best effort. Job streams survive HTTP reconnects within a running server only.
- **Interact locally.** Enable `--pty` over stdio and execute with `interactive:true`. Use `send` with a job ID and input as value. Use `list` and `cancel` to manage jobs. Omit `--compact` for the original file, editing and image tools. HTTP rejects unrestricted command mode.

## What the benchmark found

Median warm call time in milliseconds on one Apple Silicon Mac. Each cell covers 18 calls. Tokens count verbose test reply text using o200k_base.

| Client | Git | Quiet pytest | Verbose pytest | Verbose tokens | Correct | Tool OK |
|---|---:|---:|---:|---:|---:|---:|
| CmdJet 2 | 20.3 | 299.2 | 303.0 | 8 | 54/54 | 54/54 |
| Shell | 16.8 | 294.2 | 303.8 | 954 | 54/54 | 54/54 |
| RTK | 27.7 | 312.4 | 313.6 | 13 | 54/54 | 54/54 |
| Desktop Commander | 25.8 | 296.5 | 307.0 | 979 | 54/54 | 54/54 |
| Forge | 21.7 | 295.6 | 307.3 | 1,089.5 | 54/54 | 54/54 |
| Context Mode | 21.1 | 300.0 | 302.8 | 954 | 54/54 | 54/54 |

The short summary preserves the requested count and drops per-test detail. The shell led two tasks. Context Mode narrowly led verbose tests. Small timing differences can reflect noise. All tools returned the expected revisions and passing counts. These checks do not measure diagnosis of broken builds, long-term uptime or total agent cost. [Inspect all 324 trials and reproduce them](https://github.com/luckysolanki902/cmdjet/blob/main/bench/README.md).

### What happens when a build breaks?

We ran **108 additional calls** against historical Flask and Jinja regressions and a failing hiredis C build. All six clients preserved both the location and the cause on all 18 calls each. The same workloads passed with the upstream fixes applied.

| Failure | Terminal 2 median reply tokens | Shell | RTK |
|---|---:|---:|---:|
| Flask IPv6 parsing | 154 | 1,553 | 113.5 |
| Jinja variable tracking | 101 | 473 | 108 |
| Hiredis compiler error | 97 | 499 | 499 |

[All six clients, latency, raw samples and fixed controls](https://github.com/luckysolanki902/cmdjet/blob/main/bench/README.md#historical-failures). Timings varied with machine load. Only the diagnostic text was scored. The tools did not attempt repairs.

## Contribute

Install with `python -m pip install -e '.[dev]'`, run `ruff check .` and `pytest -q --cov=cmdjet --cov-fail-under=90`. See [Contributing](https://github.com/luckysolanki902/cmdjet/blob/main/CONTRIBUTING.md) and the [MIT license](https://github.com/luckysolanki902/cmdjet/blob/main/LICENSE).
