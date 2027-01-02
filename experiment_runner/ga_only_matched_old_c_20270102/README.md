# Matched GA-only control for old C (2027-01-02)

Base: `4cf413e54f19b384beaa727ce75e96c1417c6caa`. This commit only extends the existing prepared dependency evaluator admission at the serial plan, single-run prepare and Harbor live-spec gates to exact GA-only A/U. The existing predictive-read B binding and all cache/fixture/official-shared identity checks remain. No GA source, model/profile loader, Task prompt, native verifier, dependency restore, scoring or PMA mechanism change.

## Run the same ten tasks, once each

Use a clean detached checkout of the delivered commit. Wait for the C queue to finish before starting this queue, to avoid concurrent resource/transport interference. Do not rerun C. Clone/checkout nothing into its active directory. Use the actual ten C single-task configs from this batch, NOT templates or old RStan/Finance configs, and the original private Task profile. The PMA profile may remain as an identity-validation input; A/U must not launch a manager.

From the repo root (replace placeholders with absolute paths; C-configs can be supplied in any order):

```powershell
$py = '<same runner python executable>'
$private = '<new private directory outside checkout>'
$controls = Join-Path $private 'configs'
$sourceConfigs = @('<actual C config 1>', '<actual C config 2>', '<actual C config 3>', '<actual C config 4>', '<actual C config 5>', '<actual C config 6>', '<actual C config 7>', '<actual C config 8>', '<actual C config 9>', '<actual C config 10>')
& $py -B -m experiment_runner.ga_only_matched_old_c_20270102.derive_controls --output $controls @sourceConfigs
if ($LASTEXITCODE -ne 0) { throw 'Control config derivation failed' }
foreach ($n in 1..10) {
    $id = '{0:D2}' -f $n
    $cfg = Join-Path $controls "$id.json"
    $out = Join-Path $private "slot_$id"
    & $py -B -m experiment_runner prepare --config $cfg --output $out
    if ($LASTEXITCODE -ne 0) { throw "Preflight stopped at $id" }
}
# After all ten manifests have passed the pairing and identity checks below:
foreach ($n in 1..10) {
    $id = '{0:D2}' -f $n
    & $py -B -m experiment_runner run --config (Join-Path $controls "$id.json") --output (Join-Path $private "slot_$id")
    if ($LASTEXITCODE -ne 0) { throw "Stopped at $id; preserve logs and remaining slots" }
}
```

The generator only changes method to ga-only and rebinds the two checkout-local source paths, after resolving input paths. Keep its private pairing ledger. Verify the actual prepared manifests against the C manifests: same official dataset, task assets, image ID/digest, Task profile and effective model (claude-opus-5), evaluation cache binding, original script/tests hashes, Harbor revision, budgets (uncapped Task time/turns, official verifier), completion protocol and native evaluation. A/U must have no manager, no reminder delivery, no PMA bank access. Retain the existing safety, report validity and cleanup gates. Verify effective Task requests and absence of manager execution during the real runs. No additional real probes, reruns, samples, code substitutions or tests on hidden answers.

The ten tasks are frozen in derive_controls.py. Preserve all valid native outcomes and missing evaluations (unknown, not zero), failed/skipped slots, throughput, usage if available, egress, original evaluation records and cleanup. Archive and hash-check redacted evidence separately; private profiles, cache payloads, original provider responses and raw evaluator code stay on the original machine. The C and GA-only cohorts have different execution SHAs and times; report this explicitly. The code delta is evaluator admission only; one run/task is descriptive, not a definitive causal estimate.
