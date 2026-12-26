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

The standalone cmdjet-native executable allows zero commands by default. Supply comma-separated literal rules. A bare name permits **any arguments**, including options that can execute code. A rule with arguments requires an exact argument vector. Globs, shell operators, backslashes, and explicit executable paths are rejected. Use forward slashes even on Windows. Select trusted programs on a trusted PATH. Windows requires .exe programs.

Jobs inherit selected environment variables including HOME and PATH. They run as your OS user. The root constrains working directories. It cannot prevent a trusted program from reading or modifying other files, accessing stored credentials, or using the network. Use an isolated account or container for sensitive projects. Output scrubbing is best effort. Never supply credentials as command arguments. Rust masks recognized credential fields through the end of the line before storing output. It overwrites discarded buffer bytes and clears the remaining ring when released. A job's retained output expires 15 minutes after completion, checked every five seconds. Use `terminal_manage` with `{"op":"forget","id":"1"}` to drop a completed job sooner. Existing readers may finish. This does not erase output already sent to clients. Masks can suppress legitimate content and miss unrecognized values.

## Tool reference

The first three tools take an object named `request`. Use `terminal_help` with a string `topic` to see its request schema.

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

The 2.2 full directory bundle for Windows, macOS and Linux includes a Rust launcher and a private Python executable. The npm runtime and Homebrew formula use this layout. Keep the directory intact. Use the same flags with `--doctor` to inspect the selected runtime.

| Invocation | Runtime |
|---|---|
| Bundled cmdjet with --compact or --lite and basic root, limit or literal command options | Rust with the existing default command list unless explicitly overridden |
| Full server, HTTP, --pty, --approval, --history, glob rules or other advanced flags | Bundled Python |
| Any CMDJET_ or LTMCP_ environment configuration on the launcher | Bundled Python, preserving its existing configuration rules |
| Standalone cmdjet-native | Rust only, explicit flags, deny by default |
| PyPI, container and existing full and Lite single-file Python downloads | Python |

The launcher selects once at startup. A denied command never triggers a runtime switch. The native parser rejects shell syntax and backslashes even in quoted arguments. For the original parser and diagnostics, use the Python installation. Explicit history is governed by the Python history retention rules. Native expiry and forget apply only to native jobs.

Use `reserve`, `leases` and `release` for process-local advisory leases. Renew a lease by passing the returned token in value. A watch request accepts a relative file path in id and an optional prior stamp in value. Native watches reject symlinks. Plan steps may share a resource name for mutual exclusion or supply a ready substring to start a service. Service processes consume job capacity until the plan finishes. Reserve enough slots for dependent steps.

## Reproduce

Run `cargo test --release --locked --manifest-path native/Cargo.toml`, then `python -m pytest -q tests/test_native.py` after building and installing the project's dev dependencies. The Native workflow verifies the official 2.1.0 Lite archive and its size report against SHA256SUMS. It interleaves 21 paired launches per runner with an MCP client, checks tool discovery and runs a real command. A 5,000,000-byte cap blocks oversized builds. Timing reports include first, median and p95 startup. A 30 ms median miss triggers a warning since shared runners vary. Disk caches are left intact.

[2.2 engineering review](../docs/audits-2.2.md)
