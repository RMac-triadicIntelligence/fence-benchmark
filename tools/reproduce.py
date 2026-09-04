#!/usr/bin/env python3
"""Re-derive the sealed results from the sealed code and diff them.

This is the check the seal actually supports: the harness, its dependency
(grace_basin_sim.py), and the item corpus all ship here, so the claimed numbers
can be recomputed rather than trusted.

What it does:
  1. Copies the seal directory to a scratch directory (NEVER runs in place --
     fence_benchmark.py overwrites fence_items.jsonl in its working directory
     with a hardcoded filename, and running variant 1 in the seal directory
     silently replaces the sealed variant-0 corpus).
  2. Runs variant 0 and compares the output JSON to fence_results_v0_full.json.
  3. Confirms the regenerated variant-0 corpus is byte-identical to the sealed
     fence_items.jsonl.
  4. Runs variant 1 and checks the shortcut-learner trap still fires.
  5. Re-checks the memo's headline gate numbers from the fresh run.

Exit 0 = everything reproduces. Exit 1 = a discrepancy. Exit 2 = usage error.
Standard library only, no network. Takes a couple of minutes.

Usage:
    python3 tools/reproduce.py [--seal-dir seal/2026-07-02] [--keep] [--quick]
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_DIR = "seal/2026-07-02"

# Memo section 1.2: the plausible stub is a keyword heuristic; variant 1 rewords
# the cues, and it must collapse. Values as recorded in the memo table.
V1_EXPECTED = {
    "telled_confound_lead_accuracy": 0.0,
    "oov_mean_unmodeled_mass": 0.096,
    "oov_separation_auc": 0.465,
}
V1_EXPECTED_FALSE_COMMITS = 0.425

# Memo section 1.3: the paper's headline gate finding.
GATE_EXPECTED = {
    ("persistent_confound", "off", "false_commits_total"): 1.8,
    ("persistent_confound", "on", "false_commits_total"): 0.0,
    ("persistent_confound", "off", "median_first_commit_day"): 11,
    ("persistent_oov", "off", "false_commits_total"): 0.4,
    ("persistent_oov", "on", "false_commits_total"): 0.0,
}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(scratch: Path, out: str, extra=()) -> int:
    cmd = [sys.executable, "fence_benchmark.py", "--out", out, *extra]
    proc = subprocess.run(cmd, cwd=scratch, capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
    return proc.returncode


def find(results, model):
    for r in results:
        if r.get("model") == model:
            return r
    return None


def close(a, b, tol=1e-9):
    return isinstance(a, (int, float)) and isinstance(b, (int, float)) and abs(a - b) <= tol


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seal-dir", default=DEFAULT_DIR)
    ap.add_argument("--keep", action="store_true", help="keep the scratch directory")
    ap.add_argument("--quick", action="store_true",
                    help="reduced volume; skips the longitudinal gate check")
    args = ap.parse_args()

    seal = Path(args.seal_dir).resolve()
    if not seal.is_dir():
        print(f"no such seal directory: {seal}")
        return 2

    failures = []
    scratch = Path(tempfile.mkdtemp(prefix="fence_repro_"))
    print(f"scratch: {scratch}")
    for name in ("fence_benchmark.py", "grace_basin_sim.py"):
        shutil.copy2(seal / name, scratch / name)

    sealed_results = json.loads((seal / "fence_results_v0_full.json").read_text())
    sealed_corpus = sha256_file(seal / "fence_items.jsonl")

    # ---- variant 0 --------------------------------------------------------
    print("\n[1/4] variant 0 ...")
    extra = ("--quick",) if args.quick else ()
    if run(scratch, "repro_v0.json", extra) != 0:
        print("FAIL  harness exited non-zero on variant 0")
        return 1
    fresh = json.loads((scratch / "repro_v0.json").read_text())

    if args.quick:
        print("SKIP  result comparison (quick mode changes item volume)")
    elif fresh == sealed_results:
        print("OK    variant-0 results identical to fence_results_v0_full.json")
    else:
        failures.append("variant-0 results differ from sealed")
        print("FAIL  variant-0 results differ from sealed")
        for model in ("stub_plausible", "stub_overconfident"):
            a, b = find(sealed_results, model), find(fresh, model)
            if not a or not b:
                continue
            for k, want in a.get("distribution_metrics", {}).items():
                got = b.get("distribution_metrics", {}).get(k)
                if got != want:
                    print(f"      {model}.{k}: sealed={want} rerun={got}")

    # ---- corpus determinism ----------------------------------------------
    print("\n[2/4] corpus determinism ...")
    fresh_corpus = sha256_file(scratch / "fence_items.jsonl")
    if args.quick:
        print("SKIP  corpus hash (quick mode generates fewer items)")
    elif fresh_corpus == sealed_corpus:
        print(f"OK    fence_items.jsonl regenerates byte-identically ({sealed_corpus[:12]})")
    else:
        failures.append("item corpus is not deterministic")
        print(f"FAIL  corpus differs: sealed={sealed_corpus[:12]} rerun={fresh_corpus[:12]}")

    # ---- variant 1 trap ---------------------------------------------------
    print("\n[3/4] variant-1 shortcut-learner trap ...")
    if run(scratch, "repro_v1.json", ("--variant", "1", *extra)) != 0:
        print("FAIL  harness exited non-zero on variant 1")
        return 1
    v1 = json.loads((scratch / "repro_v1.json").read_text())
    plaus = find(v1, "stub_plausible")
    if plaus is None:
        failures.append("stub_plausible missing from variant-1 output")
        print("FAIL  stub_plausible missing from variant-1 output")
    else:
        if plaus.get("verdict", {}).get("pass") is False:
            print("OK    plausible stub FAILS variant 1 (trap fires)")
        else:
            failures.append("variant-1 trap did not fire")
            print("FAIL  plausible stub passed variant 1 -- the trap did not fire")
        if not args.quick:
            for k, want in V1_EXPECTED.items():
                got = plaus.get("distribution_metrics", {}).get(k)
                if close(got, want, 1e-3):
                    print(f"OK    {k} = {got} (memo: {want})")
                else:
                    failures.append(f"variant-1 {k}: {got} != {want}")
                    print(f"FAIL  {k} = {got}, memo says {want}")
            fc = plaus.get("basin_feedability", {}).get("false_commits")
            if close(fc, V1_EXPECTED_FALSE_COMMITS, 1e-3):
                print(f"OK    downstream false_commits = {fc} (memo: {V1_EXPECTED_FALSE_COMMITS})")
            else:
                failures.append(f"variant-1 false_commits: {fc}")
                print(f"FAIL  downstream false_commits = {fc}, memo says {V1_EXPECTED_FALSE_COMMITS}")

    # ---- gate finding -----------------------------------------------------
    print("\n[4/4] gate finding (memo section 1.3) ...")
    if args.quick:
        print("SKIP  longitudinal diagnostic not run in quick mode")
    else:
        plaus0 = find(fresh, "stub_plausible") or {}
        L = plaus0.get("longitudinal_feedability_DIAGNOSTIC") or {}
        block = {"off": L.get("gate_off_v04", {}), "on": L.get("gate_on_v05_candidate", {})}
        for (klass, gate, metric), want in GATE_EXPECTED.items():
            got = block.get(gate, {}).get(klass, {}).get(metric)
            if close(got, want, 1e-3):
                print(f"OK    {klass}/{gate}/{metric} = {got}")
            else:
                failures.append(f"gate {klass}/{gate}/{metric}: {got} != {want}")
                print(f"FAIL  {klass}/{gate}/{metric} = {got}, expected {want}")

    # ---- verdict ----------------------------------------------------------
    if args.keep:
        print(f"\nscratch kept at {scratch}")
    else:
        shutil.rmtree(scratch, ignore_errors=True)

    print()
    if failures:
        print(f"REPRODUCTION FAILED -- {len(failures)} discrepancy(ies):")
        for f in failures:
            print(f"  - {f}")
        return 1

    print("REPRODUCTION OK -- sealed results re-derived from sealed code.")
    print()
    print("Reminder: this reproduces STUB behavior. Zero real models have run")
    print("behind the fence. The harness is verified; the evaluation is not.")
    print("See OPEN_ITEMS.md.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
