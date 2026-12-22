# F judgment-context two-task rerun, 2026-12-22

Execution commit: `cc038c499f226c54ab899723499306311de5feb5`.
This combines the manager prompt file from `245afcb730bb2380132585ddcc7ac3f91cf9284f` with the engineering baseline `7db694a30a36d0b5af20f4afa9da45412a4cceba` and a subsequent evaluator-only fix to keep a prepared dependency bundle offline during native test execution. The earlier attempted finance run and its missing evaluation remain separate and were not overwritten.

| Order | Task | New run ID | Native CTRF | Reward | Cleanup |
| --- | --- | --- | --- | --- | --- |
| 1 | financial-document-processor | `pma-f64cfb44c8fd48d0` | 2 passed / 7 | 0 | clean |
| 2 | rstan-to-pystan | `pma-e9db823e865141c6` | 1 passed / 6 | 0 | clean |

`PMA_F_JUDGMENT_TWO_RERUN_20261222.zip` contains the redacted visible run evidence, manager requests/responses and tool receipts, Task events, delivered-reminder audit, final knowledge bank, native-evaluation summaries, runtime identity, cleanup records and response-capture reconciliation. `INDEX.json` records each member's source hash and projected hash separately, plus ZIP size and SHA-256. The ZIP and each member were checked locally for CRC, size and hash. `RESULTS.json` is a convenience summary.

Public files are projections, not original HTTP bytes. Credentials, private endpoints, hidden thinking/signatures and hidden test bodies are excluded. Original run records and controlled provider response bodies remain on the Windows experiment machine. A complete captured response is not necessarily a response containing readable reasoning; the index distinguishes capture status from returned content. No post-run model calls, Task reruns or evaluator reruns were used to build this archive.
