# 40-slot pilot: engineering-only reliability repair

The immutable evidence is archive `b93e8ef861f29dd35e151d8a8e3dc49b05e1e402`
and the original-machine read-only audit in
`E:\LongContext\_pma_overall_pilot_engineering_audit_20261221`. Slots 01–26
executed `540b3c465bacb5fcfe5902f9a1baadd5c31ad5e7`; slots 27–40 executed
`1b2efd511c7a935502b39d302164c0231e168bd2`. This repair starts at the
latter commit because its Nginx service-specific gate is the only relevant
later production change. Neither original run directory nor score is edited.

## Scope

- The official test files, their versions, scoring rules and per-task verifier
  deadlines are untouched. A prepared dependency bundle is accepted only when
  its pinned package declaration exactly matches the official script; the
  existing image, original-script, payload and offline-readiness checks remain.
  Existing bounded download preparation remains the fallback. No new cache
  bundle was built in this change, so future runs using the fallback can still
  encounter network failures. A verified offline bundle must be provided in a
  future run configuration before claiming dependency independence.
  Read-only inspection of the original 40 task packages found 7
  `apt_curl_uvx`, 1 `uvx`, and 2 `pip` official-script shapes across the 10
  distinct tasks; no package was inferred from a score.
- Harbor's verifier command now uses an outer Bash `pipefail` shell, so `tee`
  cannot hide a failing test subprocess. A legitimate failed test with a
  nonempty executed-test CTRF remains a native failure, not an engineering
  error. Missing, empty, zero-executed-test, malformed, or nonnumeric-reward
  outcomes fail the validity gate. When Harbor exits early, verifier stdout,
  stderr, CTRF and reward files are individually recovered from the still-live
  container when possible; their presence and hashes are recorded before
  cleanup. These records are diagnostic; they do not retrofit old scores.
- The Task local transport assigns a random physical-request ID and monotonic
  per-process attempt index and forwards them only over the internal Unix-socket
  hop. The gateway removes those headers
  before the upstream request. Local HTTP status and gateway stage, elapsed
  time, exception-chain **types** and conservative failure phase share that
  ID. No URL, body, credential, or exception message is logged. Gateway stage
  events are collected from Docker logs after gateway stop and before its
  normal removal. The manager's existing run/wake/call/request/attempt fields
  now add exception-chain types and conservative phase; its existing request
  and retry behavior is unchanged. Internal request IDs do not prove an exact
  association with a GA logical-call ID unless the separate Task audit can
  join them; DNS/TLS/proxy/upstream substeps are `unknown` when types do not
  distinguish them. A gateway-generated 502 is not a provider 502.
- The Nginx exception remains limited to exactly one master and its workers,
  with no extra Task writer. Before release, the same process tree is checked
  again and `nginx -t` must succeed. The verifier itself rechecks that tree and
  the health receipt. It does not stop the service needed by native tests or
  exempt other processes. A healthy Nginx can still write service logs during
  verification; this is recorded, not mistaken for a fully stopped container.
- Immediately before evaluator upload, both A and B capture the actual main
  container filesystem to a private Docker-export tar, then read back its tar
  members, byte count and SHA-256. A private manifest binds run, task, image,
  container configuration hash and mount metadata. The public archive gets
  only a nonprivate identity receipt; the tar and bind sources stay under
  `run/control/pre_verifier_private`, outside the shared spool. Capture failure
  blocks verification with a separate receipt. Docker export does **not**
  include mounted contents or running service state. These are explicit
  recovery limits, especially for Nginx; a hash or image ID alone is never
  treated as a complete restorable verifier scene.

## Zero-model acceptance

The host Harbor environment is the existing
`E:\LongContext\bench_runtime\m4\harbor-env\Scripts\python.exe`; no SDK was
upgraded. Targeted host-Harbor tests: **47 passed** (dependency declaration,
bootstrap failure, script-zero/report-missing, empty report, valid native
failure, Nginx service/extra writer, snapshot readback, and Task transport).
Manager worker tests under the production stage → vendored PMA → vendored
Harbor import order: **5 passed** (no model traffic). XML reports are local at
`zero_model_acceptance/host-harbor-tests.xml` and
`zero_model_acceptance/manager-worker-tests.xml` in this worktree.

In a temporary, network-disabled Alpine container, the real Docker export
was 8,734,720 bytes, SHA-256
`96202442a750856759e06c8a622d28c088a6b8b993cd8322e601b7e4c8fd8c88`.
After deleting that container, a temporary imported image read back
`/tmp/final.txt` as `snapshot-marker`; the imported image was removed. The
private test manifest/tar remain under `zero_model_acceptance/snapshot`.
A separate network-disabled Debian container showed `bash -o pipefail -c
'false | tee ...'` returns 1 rather than tee's 0. No model, Task or original
verifier was run.

One attempted combined test invocation incorrectly put vendored Harbor ahead
of the host Harbor used by the verifier; its five verifier tests failed at
fixture setup (`_resolve_tests` absent). The tests were rerun under the proper
separate import orders above. An unrelated legacy four-model suite also has
missing sparse-checkout `GenericAgent-main/task_trajectory.py` and outdated
profile assumptions; it is not claimed green or used as acceptance evidence.

## Still requiring a future real run

The historical 267 gateway-generated Task 502s and 34 manager ConnectErrors
cannot be retroactively localized because gateway stderr was not retained.
The new stage logs distinguish future observations but do not repair an
unproven network cause. No verified prepared bundles were created here.
Nginx's live service state is not restorable from a filesystem export, and the
future full-task Nginx gate has only offline coverage. A later authorized run
must verify snapshot size/cleanup overhead, gateway/local/GA attempt joins,
dependency-cache readiness, report recovery, and Nginx native evaluation.
