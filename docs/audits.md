# 2.0 engineering reviews

These are maintainer assessments of the preview. A+ requires a repeatable
check of the stated release goal with no significant open gaps in that scope.
A indicates strong evidence with a bounded limitation. B indicates a material
gap. A passing CI run alone cannot certify real-world security or reliability.

| Review | Grade | Verified controls and remaining evidence |
|---|---|---|
| 1. Access and isolation | A− | Authentication, compact route removal, write denials, streamed upload limits, file containment, and environment filtering including generator processes are tested. CI checks Docker UID, mount flags, network interfaces, capabilities and privilege escalation settings. Host mode still executes trusted programs with OS privileges. A hostile multi-tenant deployment is outside this design. |
| 2. Job lifecycle | A | Tests cover cancellation, slot recovery after spawn or storage errors, shutdown, orphaned pipes, PTY input, output floods and eight concurrent readers. Atomic publication passed 960 approval decisions across 40 concurrent batches. Each CI runner also tests job eviction across 200 MCP calls. A long-running soak under resource pressure is outstanding. |
| 3. Answer correctness | A | Terminal preserved all 54 expected success answers and 18/18 pairs of diagnostic markers. Three upstream fixed controls passed. CI exercises both filtered views with 25,000 lines before each failure. More than three independent failures and multiple simultaneous root causes would strengthen this result. |
| 4. Latency | A− | Two passing-suite runs and a failure run retain all samples. Median verbose latency was within 1 ms of shell in the scored passing run. The failure run shared a loaded machine. CI now checks 200 paired calls per runner. The local MCP p95 was 22.16 ms for revisions and 26.19 ms for missing refs. Build-tail latency still needs dedicated hardware. |
| 5. Context efficiency | A | Median verbose reply used eight tokens. All three failure summaries reduced median reply tokens against shell and preserved the two diagnostics. RTK was smaller on Flask. No end-to-end agent billing or follow-up call measurements. |
| 6. Privacy and retention | A− | Default history stores fingerprints. Tests inspect stored bytes, expiry by count, per-mode separation, symlink refusal and private permissions. Masked excerpts require a second opt-in. Unencrypted metadata, guessable hashes and partial secret patterns remain sensitive. |
| 7. Compatibility | A | CI runs the full suite on Linux Python 3.11–3.14 and macOS 3.13. It repeats real stdio, bearer HTTP reconnect, file tools, PTYs and approvals. Local coverage reached 92.79% with 283 tests. Coverage must reach 90% in every matrix job with no modules omitted. Wider macOS and interactive application coverage remains useful. |
| 8. Distribution and dependencies | A− | CI installs the wheel, checks both archives exclude benchmark dependencies, audits the resolved Python runtime including the pyvips image extra, and exercises a digest-pinned Docker base. npm audit still reports five high and one moderate advisory in the optional competitor lab. No automatic fix was offered. Keep the lab disposable. The local Trivy scan found zero high or critical findings in the Alpine runtime (43 OS packages plus Python inventory). CI repeats the scan on the built image. |

Reproduce with [CI](../.github/workflows/ci.yml), [passing benchmarks](../bench/README.md)
and [failure controls](../bench/README.md#historical-failures). The historical
failure cases are real prior revisions with upstream regression tests. CI checks
the stored matrices and diagnostic fixtures without installing the competitor
packages. Treat all grades as scoped judgments, not third-party certification.
