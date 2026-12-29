# Four-mode queue: slot 02 engineering diagnosis

- Execution commit: `30e2481f4d9a6f38ec9b3d5a5f283c3f885d9b66`.
- Evidence archive commit: `7d482c8becd074857c38b039ab639417c14f2734`.
- Slot 02: A / `rstan-to-pystan` / `pma-5b82d05f79e34523`. Slots 03–08 did not start.

## Confirmed cause of the stop

At Task step 20, the manager's attempted writes were rejected:

| Call | Observed rejection |
|---|---|
| C29 | `memory_add` used `r1s3`, a previously seen source that was not a displayed source in the current wake. |
| C30 | The retry ran without a fresh successful standalone `think`. |
| C32 | After a fresh standalone `think`, the retry still used `knowledge.md`. That source is allowed for reminders, not for `memory_add`. |

The standalone `think` at C31 does not reset the failed-write counter. The third rejected write triggered `PMAToolRecoveryExhausted`; the worker exited before a verified Task end. The verifier was not released. The native result is **unknown**, not zero. The final six manager requests (C27–C32) were HTTP 200 and each passed the request identity check. This stop was not a connection failure or a verifier failure.

Evidence: the slot 02 public manager `memory_response.jsonl`, `memory_tool_results.jsonl`, `memory_cycle.jsonl`, `memory_http_wire.jsonl`, and runtime `live_result.json` in the indexed ZIP. Relevant functions: `MaterialSelection._excerpt` and the failed-write counter in `ReminderToolMemoryAgent`.

## Separate cleanup defect

The launcher reported no remaining owned containers, but one owned model-channel volume remained. A separate read-only Docker listing confirmed that volume still existed. The abnormal-exit finalizer invokes `clean_owned_containers` and then `_owned_volume_clearance`; this path checks for remaining volumes but does not remove them. The residual volume is a consequence of abnormal exit, not the cause of the tool failures.

Proposed engineering-only fix: verify that a residual volume belongs to the exact run and that no container references it; preserve required diagnostic evidence, then remove only that verified volume and recheck. Fail closed on ambiguous ownership or attachment. Validate with a zero-model abnormal-exit fixture including unowned and attached volumes. Keep prompt, citation restrictions, think prerequisites, and the three-failure gate unchanged. No repair, volume deletion, evaluation, or rerun was performed in this investigation.
