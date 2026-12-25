# CmdJet Native 2.2 preview

This Rust executable serves local MCP clients over stdio. It starts without Python, Node or a daemon. Build with Rust 1.87 or newer from the repository root.

```sh
cargo build --manifest-path native/Cargo.toml --release --locked
native/target/release/cmdjet-native --root . --allow-commands "git --version" --doctor
```

Set the path in your MCP client to the resulting executable. Use the .exe suffix on Windows.

```json
{
  "mcpServers": {
    "cmdjet-native": {
      "command": "/absolute/path/to/cmdjet-native",
      "args": ["--root", "/absolute/trusted/checkout", "--allow-commands", "git status --porcelain,git --version"]
    }
  }
}
```

## Execution policy

By default the process allows zero commands. Supply comma-separated literal rules. A bare name permits **any arguments**, including options that can execute code. A rule with arguments requires an exact argument vector. Globs, shell operators, backslashes, and explicit executable paths are rejected. Use forward slashes even on Windows. Select trusted programs on a trusted PATH. Windows requires .exe programs.

Jobs inherit selected environment variables including HOME and PATH. They run as your OS user. The root constrains working directories. It cannot prevent a trusted program from reading or modifying other files, accessing stored credentials, or using the network. Use an isolated account or container for sensitive projects. Output scrubbing is best effort. Never supply credentials as command arguments. Raw output stays in memory until eviction or exit.

## Tool reference

The first three tools take an object named `request`. Use `terminal_help` with a string `topic` to see an example.

| Tool | Request |
|---|---|
| terminal_execute | `{"command":"git status --porcelain","wait":5,"brief":true}` |
| terminal_execute | `{"steps":[{"id":"a","command":"git --version"},{"id":"b","command":"git status --porcelain","after":["a"]}],"parallel":2}` |
| terminal_observe | `{"id":"1","after":0,"budget":4096,"view":"raw"}` |
| terminal_manage | `{"op":"list"}`, `{"op":"cancel","id":"1"}`, `{"op":"plan","id":"p1"}` or `{"op":"stop_plan","id":"p1"}` |
| terminal_help | `{"topic":"execute"}`, or use observe, manage or plan |

Commands accept cwd relative to root, timeout in seconds (1–43,200), and wait up to 60 seconds. Plans accept up to 16 steps, parallelism 1–8 and on_error set to continue or stop. The server admits four active plans. It keeps up to 32 plans and 64 jobs. The default job limit is eight. Set --max-jobs from 1 to 32. A frame is limited to 1 MiB and there are 16 in-flight tool calls.

Read the last 256 KiB of combined output using independent byte cursors. Pass next as after. Lost bytes are counted. Raw results paginate. Filtered results consume the available window and include raw_after for recovery. The summary view returns the last eight lines. The errors view matches diagnostic keywords and search uses a literal match. Both budget and token_budget cap **bytes**. Use terminal_manage to cancel jobs. Windows process tree cleanup uses taskkill and is best effort, especially after a parent exits.

## Compatibility

Keep the existing 2.1 runtime for file and HTTP tools, PTYs, interactive approvals, history, leases, readiness conditions, resource locking, full help schemas, environment-based configuration and richer summaries. This opt-in preview has a separate argument parser and MCP implementation. It does not replace any installed 2.1 package.

## Reproduce

Run `cargo test --release --locked --manifest-path native/Cargo.toml`, then `python -m pytest -q tests/test_native.py` after building and installing the project's dev dependencies. The Native workflow verifies the official 2.1.0 Lite archive and its size report against SHA256SUMS. It interleaves 21 paired launches per runner with an MCP client, checks tool discovery and runs a real command. A 5,000,000-byte cap blocks oversized builds. Timing reports include first, median and p95 startup. A 30 ms median miss triggers a warning since shared runners vary. Disk caches are left intact.

[2.2 engineering review](../docs/audits-2.2.md)
