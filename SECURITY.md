# Security

This project runs commands on your machine on behalf of an AI assistant. Treat
it accordingly.

## Threat model

A server is one trust domain. Every authenticated client can see and control
its jobs, leases and retained diagnostics. Use a separate server and OS account or
VM for each trust boundary. Prefer stdio. Use private bearer-authenticated
HTTP behind TLS when reconnection is required. Secret URLs can leak via proxies.

Allowed programs run with the server account's privileges. They can execute
project code, access home files, write, or contact the network. Even Git and
test runners can invoke other programs. Treat repository content and tool
output as untrusted. Use the isolated container with a disposable checkout
free of credentials, or a dedicated VM. Do not expose a personal machine to
untrusted agents. Never send credentials through PTY input.

Compact output masks some common secret patterns. Chunk boundaries, alternative
formats and legacy tools can reveal sensitive data. Child environment filtering
keeps HOME and PATH. Opt-in history stores command and diagnostic fingerprints in SQLite.
Fingerprints can reveal repeated or predictable values. The optional
`--history-excerpts` flag stores up to 100 masked diagnostic lines per run in
a separate database. Use a dedicated external directory with permissions 0700.
Each mode retains the latest 100 records. Older preview databases are ignored
and must be cleared separately. SQLite storage is unencrypted.
Stop the server and remove its dedicated history directory to clear records.

- **Allowlist, deny by default** — only listed programs run; unknown is denied.
- **No shell** — one program per call, executed with `shell=False`; pipes,
  chaining, redirects and command substitution are rejected.
- **File-tool and cwd containment** — paths are fully resolved (symlinks, `..`) and must stay
  inside the configured root.
- **Built-in file tool writes are opt-in** — disabled unless started with `--allow-write`.
- **Approvals are local** — with `--approval`, a non-allowlisted command is run
  only after a human on the server machine approves it (once, or always →
  persisted to the JSON allowlist). A remote caller can request but never
  self-approve.
- **Fail closed** — HTTP transport refuses to start without a credential
  (bearer token ≥16 chars, or a ≥24-char secret path segment).

## Deploying safely over the internet

- Always use a bearer token. An obscure tunnel URL is **not** a security control.
- Put **Cloudflare Access** (or an equivalent identity proxy) in front of the
  tunnel so unauthenticated requests never reach the server.
- Pin `--allowed-hosts` to your exact tunnel hostname.
- Run as a **low-privilege user**, ideally inside a container or VM.
- Keep write access off unless you need it; scope the root to one project.

## Reporting a vulnerability

Please open a private security advisory on the repository, or contact the
maintainer directly, rather than filing a public issue. Include reproduction
steps and the impact you observed.
