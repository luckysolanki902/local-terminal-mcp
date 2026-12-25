# 2.0 engineering reviews

These eight maintainer reviews cover the preview. A means the scoped checks
passed with small residual risks, B means useful evidence with material gaps,
and C means further controls are needed for broader use. These are engineering
judgments, not independent certifications. Reproduce with the commands in
[CI](../.github/workflows/ci.yml) and the [benchmark guide](../bench/README.md).

| Review | Grade | Evidence and remaining work |
|---|---|---|
| 1. Access and isolation | B− | After Linux CI exposed a file-approval race, atomic publication passed 960 decisions across 40 concurrent batches. Policy and preflight tests cover denied commands and paths. Real HTTP tests verify missing credentials, compact route removal and reconnect. Docker starts as non-root with a read-only mount and no network. Host programs still carry OS privileges. Require separate instances for different trust domains. |
| 2. Job lifecycle | B+ | Exercised cancellation, timeouts, output floods, PTYs, job limits, dependency skips and readiness. No soak test of detached descendants. Readiness is a one-time signal. |
| 3. Answer correctness | B | All 54 scored responses matched, with additional diagnostic, Unicode and history tests. Regex summaries need more real failing suites and mixed-language cases. |
| 4. Latency | B+ | Two 324-call runs retained. Median verbose latency came within 1 ms of the shell on the second run. Cold start was 582 ms. One machine and 18 observations per task give limited tail evidence. |
| 5. Context efficiency | A− | Eight median verbose reply tokens, 207 initial tool-list tokens and explicit gap reporting. Deferred schema lookups and extra diagnostic reads can erase savings. |
| 6. Privacy and retention | B− | Child environment checks, optional external SQLite storage, record limits and masking tests. Diagnostic snippets can contain secrets. Retention is count-based and local history is unencrypted. |
| 7. Compatibility | B | Local stdio and HTTP, PTY echo, legacy tests and Docker startup passed. CI covers Linux 3.11–3.14 and macOS 3.13. No Windows process-group support or interactive application matrix. |
| 8. Distribution and dependencies | B− | Clean resolved Python runtime pip-audit, lint, image build and 244 local tests at 70.86% line coverage. npm audit reported five high and one moderate finding in benchmark-only dependencies. Keep that lab disposable and outside CI. Runtime dependency ranges and the image tag remain mutable. |

Release decisions should also check the latest PR jobs. The optional Pillow
extra, container OS package inventory and a public network deployment need
separate review. The full server includes legacy routes with lower coverage.
