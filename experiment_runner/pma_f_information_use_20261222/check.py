"""Restore and check public replay inputs locally. No provider or Task calls."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check(condition, label):
    if not condition:
        raise ValueError(label)


def read(name):
    return (ROOT / name).read_bytes()


def systems_for(doc):
    systems = {}
    for name, expected in doc["system_utf8_sha256"].items():
        data = read("systems/" + name + ".txt")
        check(digest(data) == expected, name)
        systems[name] = data.decode("utf-8")
    old = "whether its judgments and actions reflect that information."
    new = ("whether the task agent would have judged or acted differently "
           "if it had made full use of that information.")
    for variant in ("base", "conditional"):
        a, b = systems["A_" + variant], systems["B_" + variant]
        check(a.count(old) == 1 and a.replace(old, new) == b, variant)
        check(any(line.startswith("1. Judge and present material.") and old in line
                  for line in a.splitlines()), "step 1")
    base = systems["A_base"]
    suffix = systems["A_conditional"][len(base):]
    check(suffix.startswith("\n\n"), "soft prompt")
    for arm in "ABC":
        check(systems[arm + "_conditional"] == systems[arm + "_base"] + suffix, arm + " soft prompt")
    a_lines = base.splitlines()
    c_lines = systems["C_base"].splitlines()
    check(len(a_lines) == len(c_lines), "C line count")
    changes = [a for a, c in zip(a_lines, c_lines) if a != c]
    check(len(changes) == 3 and all(line.startswith(prefix) for line, prefix in zip(
        changes, ("You are ", "- Before each call to send_reminder or memory_add", "1. Judge "))),
        "C role, think principle and step 1")
    return systems


def archive_bytes(doc, name, args):
    expected = doc["public_archive_sha256"][name]
    if args.archives:
        blob = (args.archives / name).read_bytes()
    else:
        spec = doc["frozen_source_archive"] + ":" + doc["path"] + "/" + name
        blob = subprocess.check_output(["git", "-C", str(args.repo), "cat-file", "blob", spec])
    check(digest(blob) == expected, name)
    return blob


def restore(archive, row):
    """Only the first request and writes completed strictly before it can enter the seed."""
    def records(name):
        path = row["source_prefix"] + "manager/memory_" + name + ".jsonl"
        with archive.open(path) as stream:
            for line in stream:
                yield json.loads(line)

    site, cut = row["site"], row["first_call"]
    first = next(r for r in records("payload") if r["cycle_step"] == row["wake"])
    check(first["call_sequence"] == cut, site)
    request = {k: first[k] for k in ("system", "prompt", "message_history", "tools")}
    writes = {}
    for resp in records("response"):
        if resp["call_sequence"] >= cut:
            break
        for call in resp.get("tool_calls") or []:
            if call["name"] == "memory_add":
                writes[call["id"]] = call["arguments"]
    bank = []
    for result in records("tool_results"):
        if result["call_sequence"] >= cut:
            break
        for entry in result["tool_results"]:
            receipt = json.loads(entry["content"])
            if receipt["action"] == "add" and receipt["success"]:
                value = json.loads(writes[entry["tool_use_id"]])["content"]
                bank.append({"id": receipt["memory_id"], "content": value})
    seed = {"request": request, "initial_knowledge": bank}
    raw = (json.dumps(seed, ensure_ascii=False, indent=2) + "\n").encode()
    check(digest(raw) == row["public_seed_sha256"], site + " public seed")
    return seed


def seed_for(archive, row, systems, exclusions):
    site = row["site"]
    seed = restore(archive, row)
    check(set(seed) == {"request", "initial_knowledge"}, site)
    request, bank = seed["request"], seed["initial_knowledge"]
    check(set(request) == {"system", "prompt", "message_history", "tools"}, site)
    check(request["system"] == systems["A_base"], site)
    check([t["function"]["name"] for t in request["tools"]] == ["memory_read", "think"], site)
    history = request["message_history"]
    check(len(history) == row["first_history_messages"], site)
    for item in exclusions:
        if item["site"] == site:
            message = history[item["message_index_zero_based"]]
            check(message["role"] == "assistant" and item["field"] == "thinking_blocks", site)
            check(message.pop("thinking_blocks") == "[provider-private blocks excluded]"
                  == item["value"], site)
    check(all("thinking_blocks" not in msg for msg in history), site)
    rounds = [json.loads(line)["round"] for line in request["prompt"].splitlines()
              if line.startswith("{")]
    check(rounds == list(range(row["wake"] - 3, row["wake"] + 1)), site)
    check(len(bank) == len({item["id"] for item in bank}) == row["bank_count"], site)
    lines = ["[" + item["id"] + "] " + item["content"] for item in bank]
    receipt = "<memory_bank>\n" + "\n".join(lines) + "\n</memory_bank>"
    check(digest(receipt.encode()) == row["first_read_public_content_sha256"], site)
    return seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, help="new folder for A/, B/ and C/ inputs")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--archives", type=Path, help="folder containing the four original ZIP files")
    source.add_argument("--repo", type=Path, default=Path.cwd(), help="Git repo with the frozen source commit")
    args = parser.parse_args()
    for line in read("SHA256SUMS").decode().splitlines():
        expected, name = line.split("  ", 1)
        check(digest(read(name)) == expected, name)
    doc = json.loads(read("manifest.json"))
    systems = systems_for(doc)
    seeds = {}
    for name in doc["public_archive_sha256"]:
        with zipfile.ZipFile(io.BytesIO(archive_bytes(doc, name, args))) as archive:
            for row in doc["sites"]:
                if row["source_zip"] == name:
                    seeds[row["site"]] = seed_for(archive, row, systems, doc["projection_exclusions"])
    rows = list(csv.DictReader(read("order.csv").decode("utf-8-sig").splitlines()))
    check(len(seeds) == len(doc["sites"]) == 9 and len(rows) == 54, "counts")
    check([int(r["number"]) for r in rows] == list(range(1, 55)), "order")
    check(Counter((r["site"], r["arm"], r["rep"]) for r in rows) ==
          Counter((k, a, n) for k in seeds for a in "AB" for n in "123"), "schedule")
    for a, b in zip(rows[::2], rows[1::2]):
        check(a["site"] == b["site"] and a["rep"] == b["rep"] and a["arm"] != b["arm"], "pair")
    triple = list(csv.DictReader(read("order_ABC.csv").decode("utf-8-sig").splitlines()))
    check([int(r["number"]) for r in triple] == list(range(1, 82)), "ABC order")
    def key(r):
        return r["site"], r["rep"], r["arm"]
    check([key(r) for r in triple if r["arm"] != "C"] == [key(r) for r in rows], "AB preserved")
    for i in range(0, 81, 3):
        block = triple[i:i + 3]
        check(len({(r["site"], r["rep"]) for r in block}) == 1
              and {r["arm"] for r in block} == set("ABC"), "ABC block")
    for offset in range(3):
        check(Counter((r["site"], r["arm"]) for r in triple[offset::3]) ==
              Counter((site, arm) for site in seeds for arm in "ABC"), "balanced positions")
    print("PASS: 9 seeds, 9 readbacks, 6 systems. ABC: 81 wakes, AB alternative: 54. No model calls.")
    if args.export:
        args.export.mkdir(parents=True, exist_ok=False)
        for arm in "ABC":
            target = args.export / arm
            target.mkdir()
            for site, seed in seeds.items():
                request = dict(seed["request"], system=systems[arm + "_base"])
                data = dict(request=request, initial_knowledge=seed["initial_knowledge"])
                (target / (site + ".json")).write_bytes(json.dumps(data, ensure_ascii=False).encode())
        print("Exported 27 inputs to", args.export)


if __name__ == "__main__":
    main()
