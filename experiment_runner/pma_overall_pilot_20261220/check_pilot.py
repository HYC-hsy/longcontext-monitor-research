"""Read-only pilot checks. Run from the pinned runtime, before and after prepare."""
import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = "540b3c465bacb5fcfe5902f9a1baadd5c31ad5e7"
HARBOR = "459ff6ec99417589b7f679d14ddf3b3f0ae4f1dc"
ORDER_SHA = "8889093b7d6874afe76d11b0bf8497b73b852174a557798ef24e0b56a1d56f18"
MODELS = {
    "task": {"model": "claude-opus-5", "temperature": 1, "max_tokens": 64000, "max_retries": 4},
    "pma": {"model": "claude-opus-5-5", "provider": "anthropic", "api_mode": "messages",
            "thinking_type": "adaptive", "reasoning_effort": "high", "temperature": 1,
            "max_tokens": 8192, "max_retries": 8, "connect_timeout": None, "read_timeout": 300},
}


def require(ok, where):
    if not ok:
        raise SystemExit("STOP: " + where)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_config(path):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    require(head == RUNTIME, "use the execution commit, not the materials checkout")
    data = (HERE / "overall_pilot_order.csv").read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(data).hexdigest() == ORDER_SHA, "schedule hash")
    rows = list(csv.DictReader(data.decode().splitlines()))
    template = read(HERE / "pilot.template.json")
    cfg = read(path)
    # Only machine-local path values may change. Credentials stay local.
    template["dataset"]["source_git"] = cfg["dataset"]["source_git"]
    for group in ("paths", "profiles"):
        for key in template["environment"][group]:
            template["environment"][group][key] = cfg["environment"][group][key]
    require(cfg == template and "CHANGE_ME" not in json.dumps(cfg), "configuration or unfilled paths")
    paths = cfg["environment"]["paths"]
    require(Path(paths["ga_source"]).resolve() == Path("GenericAgent-main").resolve(), "GA checkout")
    require(Path(paths["bench_root"]).resolve() == Path("long_context_bench").resolve(), "bench checkout")
    require(len(rows) == len(cfg["slots"]) == 40, "slot count")
    for n, (row, slot) in enumerate(zip(rows, cfg["slots"]), 1):
        require(row["code_commit"] == RUNTIME and int(row["sequence"]) == n and
                slot == dict(task=row["task"], method=row["method"], occurrence=int(row["round"])),
                f"slot {n} schedule")
    print("OK: 40 frozen slots, runtime", head, "config SHA-256", hashlib.sha256(path.read_bytes()).hexdigest())
    return rows, cfg


def check_prepared(root, rows, cfg):
    require(not (root / "run_claim.json").exists(), "queue already claimed")
    prep = read(root / "selection_preparation.json")
    plan = read(root / "experiment_plan.json")
    require(not prep["remaining_not_started"] and len(prep["slots"]) == len(plan["slots"]) == 40,
            "incomplete preparation")
    assets, profile_hashes = {}, set()
    for n, (row, item) in enumerate(zip(rows, prep["slots"]), 1):
        task, repeat, arm = row["task"], int(row["round"]), row["arm"]
        slot = root / f"{n:02d}-{task}-r{repeat}"
        require(item["status"] == "prepared_not_authorized" and item["order"] == n and
                (item["task"], item["occurrence"], item["method"]) == (task, repeat, row["method"]),
                f"slot {n} preparation")
        manifest = read(slot / "manifest.json")
        identity = manifest["runtime_startup_identity"]
        require(identity["code_commit"] == RUNTIME and identity["harbor_commit"] == HARBOR and
                manifest["official_source_git_commit"] == cfg["dataset"]["commit"], f"slot {n} identity")
        actual, = manifest["planned_order"]
        candidate = "pma_predictive_read_context_v1" if arm == "B" else "U"
        require((actual["task"], actual["repeat"], actual["condition"], actual.get("research_candidate", "U"))
                == (task, repeat, arm, candidate) and ("worker_environment" in manifest) == (arm == "B"),
                f"slot {n} arm")
        settings = manifest["config"]
        require(manifest["resolved_models_public"] == MODELS, f"slot {n} model profile")
        profile_hashes.add((manifest["task_profile_sha256"], manifest["pma_profile_sha256"]))
        require(settings.get("manager_continuation_mode") == ("receipt_only" if arm == "B" else None)
                and settings["pma_batch_rounds"] == 4, f"slot {n} manager")
        policy = settings["runtime_policy"]
        require(policy["requested"] == cfg["runtime_policy"] and settings["agent_wall_seconds"] is None
                and settings["task_turns_max"] is None and policy["effective_task_turns"] is None
                and policy["effective_agent_seconds"] is None and policy["outer_timeout_seconds"] is None
                and settings.get("evaluation_bootstrap_protocol", "original") == "original",
                f"slot {n} limits or evaluation")
        asset = manifest["assets"][task]
        require(asset == assets.setdefault(task, asset) and asset["verifier_timeout_multiplier"] == 1,
                f"slot {n} task assets, image or verifier")
    require(len(profile_hashes) == 1 and len(assets) == 10, "profiles or tasks")
    print("OK: 40 manifests, 10 matching asset sets, 20 A and 20 B. No models called.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--prepared", type=Path)
    args = parser.parse_args()
    schedule, config = check_config(args.config)
    if args.prepared:
        check_prepared(args.prepared, schedule, config)
