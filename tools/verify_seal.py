#!/usr/bin/env python3
"""Verify the fence-benchmark verification seal.

Checks:
  1. SEAL hash in FENCE_SEAL_HASH.txt == sha256(manifest)   (manifest self-hash)
  2. Every file in manifest["files"] present and byte-identical
  3. Every provenance sidecar agrees with the manifest
  4. No undeclared file added to the seal directory

Exit 0 = intact. Exit 1 = broken. Exit 2 = usage error.
Standard library only, no network.

Usage:
    python3 tools/verify_seal.py [seal/2026-07-02]
"""
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_DIR = "seal/2026-07-02"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_one(directory: Path, pattern: str) -> Path:
    matches = sorted(directory.glob(pattern))
    if len(matches) != 1:
        print(f"FAIL  expected exactly one {pattern} in {directory}, found {len(matches)}")
        sys.exit(1)
    return matches[0]


def main() -> int:
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_DIR)
    if not directory.is_dir():
        print(f"usage: verify_seal.py [SEAL_DIR]   (no such directory: {directory})")
        return 2

    failures = []
    seal_path = find_one(directory, "*_SEAL_HASH.txt")
    manifest_path = find_one(directory, "*_SEAL_MANIFEST.json")

    m = re.search(r"\bSEAL\s+([0-9a-f]{64})\b", seal_path.read_text(encoding="utf-8"))
    if not m:
        print(f"FAIL  no SEAL hash in {seal_path.name}")
        return 1
    declared = m.group(1)

    actual = sha256_file(manifest_path)
    if actual == declared:
        print(f"OK    seal self-hash      {manifest_path.name}")
    else:
        failures.append("manifest self-hash mismatch")
        print(f"FAIL  seal self-hash      {actual} != {declared}")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = manifest.get("files", {})
    sidecars = manifest.get("provenance_sidecars", {})

    for name, want in sorted(files.items()):
        target = directory / name
        if not target.is_file():
            failures.append(f"missing: {name}")
            print(f"FAIL  missing            {name}")
            continue
        got = sha256_file(target)
        if got == want:
            print(f"OK    {want[:12]}     {name}")
        else:
            failures.append(f"hash mismatch: {name}")
            print(f"FAIL  hash mismatch      {name}")
            if name == "fence_items.jsonl":
                print("      NOTE: the harness rewrites fence_items.jsonl in its working")
                print("      directory on every run. If you ran fence_benchmark.py inside")
                print("      the seal directory, this is why. Use tools/reproduce.py, which")
                print("      copies to a scratch directory first. Restore from git.")

    for name in sorted(files):
        side_path = directory / f"{name}.provenance.json"
        if not side_path.is_file():
            failures.append(f"missing sidecar: {name}")
            print(f"FAIL  no sidecar         {name}")
            continue
        side = json.loads(side_path.read_text(encoding="utf-8"))
        problems = []
        if side.get("sha256") != files[name]:
            problems.append("sha256 disagrees with manifest")
        embedded = sidecars.get(name)
        if embedded is not None and embedded != side:
            problems.append("differs from manifest's embedded copy")
        if problems:
            failures.extend(f"{name}: {p}" for p in problems)
            print(f"FAIL  sidecar            {name}: {'; '.join(problems)}")
        else:
            print(f"OK    sidecar agrees     {name}")

    allowed = set(files) | {f"{n}.provenance.json" for n in files}
    allowed |= {manifest_path.name, seal_path.name}
    extra = sorted({p.name for p in directory.iterdir() if p.is_file()} - allowed)
    if extra:
        for name in extra:
            print(f"FAIL  undeclared file    {name}")
        failures.append(f"{len(extra)} undeclared file(s)")
    else:
        print("OK    no undeclared files in seal directory")

    print()
    if failures:
        print(f"SEAL BROKEN -- {len(failures)} problem(s):")
        for f in failures:
            print(f"  - {f}")
        return 1

    print(f"SEAL INTACT -- {len(files)} artifacts verified in {directory}")
    print(f"locked: {manifest.get('locked', 'unknown')}")
    print()
    print("Unlike an attestation-only seal, this one ships the harness, its dependency,")
    print("and the corpus. Run tools/reproduce.py to re-derive the results from scratch.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
