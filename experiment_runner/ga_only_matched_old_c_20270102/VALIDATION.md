# Offline validation, 2027-01-02

Base: 4cf413e54f19b384beaa727ce75e96c1417c6caa.

- 48 tests passed using Python from the existing host Harbor environment: the full runner frontend and prepared dependency cache tests, plus the new single-run and Harbor live-spec admission tests and existing A/B terminal identity test. The real prepared-bundle admission must be A/U or predictive-read B; unsupported pairings, fake-only, and non-official shared evaluation are rejected. The hook test stops at the actual bundle identity checker using a sentinel, not a live evaluator.
- Ten-config derivation smoke test with local test inputs, the genuine prior cache manifest paths, and reversed config ordering succeeded; output order and each dependency binding matched. These were not the new C experiment's actual configurations.
- A zero-model real prepare for largest-eigenval reached official image inspection, but Docker Desktop Linux engine was not available on this session (missing dockerDesktopLinuxEngine named pipe). No actual manifest was produced. Do not treat this as a full environment preflight or a verified native evaluator execution. No Docker daemon/containers were started, stopped or changed.
- No real model requests, Task executions or official evaluations, no changes to the C queue or original run directories. Use fresh controls derived from the actual C batch, and complete ten real zero-model preflights on the execution machine before launching.
