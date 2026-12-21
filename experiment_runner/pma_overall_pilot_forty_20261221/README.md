# PMA overall pilot: 40 attempted slots

This is a visible-only, redacted diagnostic archive. It is not raw provider HTTP,
not a hidden-test archive, and not a clean single-code-commit experiment.

The frozen 40-slot order and material version came from
`f099ce6ca7f00c26a48a7a79ad6e07d6395c5e75`. Slots 01–26 used runtime
`540b3c465bacb5fcfe5902f9a1baadd5c31ad5e7`; slots 27–40 used
`1b2efd511c7a935502b39d302164c0231e168bd2`, which only changes the
native-verifier Nginx service guard and its test. The first, separately
interrupted predecessor attempt is not counted among these 40 slots.

The queue stopped after slot 25 because the verifier guard rejected live
Nginx processes. A separate queue attempted slot 26 under the same original
runtime and hit the same guard. A third queue used the new runtime for only
the never-started slots 27–40. Neither blocked Nginx slot was rerun or
backfilled. The new service exception was verified offline, but the third
queue contained no new Nginx task, so the exception was not exercised in a
new real Nginx evaluation.

All 40 slots were attempted exactly once across the three counted queues.
Twenty-one have native evaluations: six reward 1 and fifteen reward 0.
Nineteen have unavailable native evaluations and reward **unknown**, not 0.
All 40 run status records report cleanup confirmed. These counts do not
support a PMA-vs-GA effect claim: the code changed during the batch,
evaluations are missing, and each task-condition-round has one attempt.

`RESULTS.json` and `results.csv` give the per-slot facts and missing values.
Eight ZIPs, five slots each, hold the full available Task visible event
stream, manager visible payloads and responses when applicable, memory
operations and receipts, reminder-delivery audit, native result summaries,
runtime policy and cleanup evidence. They also contain the actual outbound
manager request metadata and a response-capture reconciliation. ZIP member
bytes and CRC were checked locally. Each per-ZIP index maps the local source
record to its own SHA-256 and the distinct redacted projection SHA-256.

The public projection excludes credentials, authorization headers, private
endpoints and Windows host paths; provider-private thinking/signatures and
raw service response bodies; private model profiles; and hidden verifier
source or assertion bodies. Native CTRF is represented by test names/status
and summary only; its original hash is retained in the result record.
Redaction was applied only to the public copies, never to live model inputs
or original run records. A source hash is provenance, not a claim that the
projection has identical bytes. Controlled raw provider bodies and private
run originals remain local. Some stderr/stdout sections containing opaque
provider blocks were replaced by a marker where no safe partial projection
was possible; structured visible responses remain separately present.

Token/cost totals that cannot be established from preserved source records
are `unknown`. A request field and an HTTP 200 do not prove the provider's
internal sampling settings. The archive's final SHA-256 index is
`DELIVERY_INDEX.json`.
