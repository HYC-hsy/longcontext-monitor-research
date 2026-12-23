"""Read-only checks. Run from the root of the selected candidate checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

PACK = Path(__file__).resolve().parent


def same(label, actual, expected):
    if actual != expected:
        raise SystemExit(f"Mismatch: {label} (expected {expected!r}, got {actual!r})")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_manifest(path, slot, rt, task):
    manifest = read(path)
    plan = read(path.with_name("plan.json"))
    identity = manifest["runtime_startup_identity"]
    same("execution commit", identity["code_commit"], slot["commit"])
    same("Harbor", identity["harbor_commit"], rt["harbor_commit"])
    same("dataset", manifest["official_source_git_commit"], rt["dataset_commit"])
    same("models", manifest["resolved_models_public"], rt["models"])
    same("slot count", len(manifest["planned_order"]), 1)
    for doc in (plan, manifest["planned_order"][0]):
        same("task", doc["task"], slot["task"])
        for key in ("condition", "research_candidate"):
            same(key, doc[key], rt[key])
    config = manifest["config"]
    for doc in (plan, config):
        for key in ("pma_batch_rounds", "evaluation_bootstrap_protocol"):
            same(key, doc[key], rt[key])
        same("dependency manifest", doc["evaluation_cache"]["manifest_sha256"],
             task["dependency_manifest_sha256"])
    same("runtime policy", plan["runtime_policy"], rt["runtime_policy"])
    same("effective policy request", config["runtime_policy"]["requested"], rt["runtime_policy"])
    for key in ("manager_continuation_mode", "harbor_whole_trial_retries"):
        same(key, config[key], rt[key])
    for key, value in task["assets"].items():
        same(key, manifest["assets"][slot["task"]][key], value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("order", type=int, choices=range(1, 7))
    parser.add_argument("--manifest", type=Path, help="slot manifest.json after prepare")
    args = parser.parse_args()
    for line in (PACK / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        same(name, hashlib.sha256((PACK / name).read_bytes()).hexdigest(), digest)
    schedule = read(PACK / "schedule.json")
    slot = schedule["runs"][args.order - 1]
    same("order", slot["order"], args.order)
    letter = slot["version"]
    version = schedule["versions"][letter]
    same("schedule commit", slot["commit"], version["commit"])
    for ref, key in (("HEAD", "commit"), ("HEAD^{tree}", "tree")):
        actual = subprocess.check_output(["git", "rev-parse", ref], text=True).strip()
        same(ref, actual, version[key])
    subprocess.run(["git", "diff", "--quiet", "HEAD", "--"], check=True)
    source = Path.cwd() / schedule["prompt_source"]
    sys.path.insert(0, str(source.parents[2]))
    from memory_agent.memory import reminder_tool_memory_agent as agent
    same("prompt source", Path(agent.__file__).resolve(), source.resolve())
    base = agent.THINK_REMINDER_SYSTEM
    for tag, prompt in (("base", base), ("conditional", base + "\n\n" + agent.PUBLIC_FORECAST_REMINDER)):
        digest = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
        same(tag, digest, version["system_sha256"][tag])
        same(tag, hashlib.sha256((PACK / "systems" / f"{letter}_{tag}.txt").read_bytes()).hexdigest(), digest)
    if args.manifest:
        check_manifest(args.manifest, slot, schedule["runtime"], schedule["tasks"][slot["task"]])
    scope = "package + checkout + systems" + (" + prepared slot" if args.manifest else "")
    print(f"OK {slot['order']} {letter} {slot['task']} {slot['commit']} ({scope})")


if __name__ == "__main__":
    main()
