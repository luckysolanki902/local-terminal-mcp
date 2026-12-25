# CmdJet Native 2.2 engineering review

These are maintainer grades of the Rust preview, using the eight categories and rubric from [2.0](audits.md). The scope is local stdio use on a trusted workstation. This review does not certify safe execution of untrusted programs.

| Review | Grade | Evidence and remaining risk |
|---|---|---|
| 1. Access and isolation | A− | An empty rule set denies execution. Tests cover precise argument matching, shell operators, malformed requests, traversal, working directories outside the root, and a POSIX symlink. A program granted arbitrary arguments still acts with the user's privileges. The working directory check cannot isolate a malicious program. |
| 2. Job lifecycle | A− | Exercised overlapping commands, 72 jobs with eviction at 64, cancellation, timeout, dependency failure, plan cancellation, and recovery after a rejected spawn. There is no long-duration soak. Detached descendants and Windows descendants after their parent exits remain a limitation. |
| 3. Answer correctness | A− | An actual Git repository tests porcelain output and a failing HEAD lookup. Tests check output, exit status, combined stderr, UTF-8 boundaries, loss and cursors, independent readers, and failed dependencies. Summary and error matching are deliberately simpler than Python. |
| 4. Latency | B | Evaluate first launch separately from the median. A local first measured start exceeded 30 ms. Warm filesystem caches can hide loader and platform checks. See the Native workflow comparison artifacts for the paired benchmark. |
| 5. Context efficiency | A− | A fixture emitting over 160,000 bytes returns the expected single diagnostic. Tested the smaller of two byte budgets, status-only reads and recovery of the raw window. No tokenizer or model billing claims. |
| 6. Privacy and retention | B+ | Tested removal of a private environment variable, masking across cursor boundaries, malformed bytes and output floods. Retained output is bounded to 256 KiB per job in memory. Redaction cannot guarantee secrecy of partial or arbitrary secrets. No persistent history. |
| 7. Compatibility | B | Exercises the four tools using an independent Python MCP client. The Rust server omits HTTP, PTY, approval prompts, resource locks, history, leases and full JSON schema discovery. Keep 2.1 for these use cases. |
| 8. Distribution and dependencies | A− | Locked builds, size check, checksum-verified 2.1 comparison inputs and read-only CI. Cargo audit 0.23.0 checked 15 lockfile entries against 1,691 RustSec advisories with no findings. This preview has no signed releases or registry distribution. |

Run the checks in [the build guide](../native/README.md) and run `cargo audit` from the native directory to refresh the advisory result. Python coverage does not measure Rust coverage.
