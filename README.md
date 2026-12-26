# Fence Benchmark — verification seal

A sealed, reproducible verification of the fence benchmark: a harness that
tests whether a small local model, constrained to an enumerated read
vocabulary, produces interpretation distributions good enough to feed the
Grace basin without the basin committing to things the owner never meant.

**Sealed** 2026-07-02T06:28:48-05:00 · `cd6a96a0252e4614e2e6b0535190e94394cb889ed003e99f3ac33c60d850b452`

## The headline, and the caveat that goes with it

The harness works. Fed the real `grace_basin_sim.py`, it reproduces its own
calibration, its two stubs pass and fail exactly as designed, the held-out
variant-1 trap catches a keyword shortcut-learner, and the paper's central
finding reproduces to three decimals:

| persistent confound | gate off | gate on |
|---|---|---|
| false commits / stream | **1.800** | **0.000** |
| median first false-commit day | 11 | — |

A failure that emerges only from the interaction of honest per-event
interpretation with long-horizon log-space pooling, closed by a mechanism that
spans both. That is executable behavior, not prose.

**And it is still stubs.** Zero real models have run behind the fence. The
harness is verified; the evaluation is not, and no code closes that gap — it
needs owner hardware. See [`OPEN_ITEMS.md`](OPEN_ITEMS.md).

## What makes this seal different

It ships the harness, its dependency, and the item corpus. So the numbers are
**recomputable**, not merely attested:

```bash
python3 tools/verify_seal.py   # seal integrity
python3 tools/reproduce.py     # re-derive the results from scratch (~2 min)
```

Both exit 0. `reproduce.py` re-runs variant 0 and confirms
`fence_results_v0_full.json` comes back **byte-identical**, confirms the item
corpus regenerates to the same SHA-256, fires the variant-1 trap, and re-checks
the gate numbers. Standard library only, no network.

Verified independently on 2026-09-01: every quantitative claim in the memo
reproduces. See [`FINDINGS.md`](FINDINGS.md).

## Careful: don't run the harness in the seal directory

`fence_benchmark.py` writes `fence_items.jsonl` to its working directory with a
hardcoded filename. That file is also a sealed, hash-pinned artifact. A single
`--variant 1` run inside `seal/` silently replaces the sealed variant-0 corpus
with a different one under the same name.

`tools/reproduce.py` copies to a scratch directory and never runs in place. Use
it. CI catches the clobber if it happens anyway.

## Layout

```
seal/2026-07-02/   14 sealed files, byte-identical. DO NOT EDIT, DO NOT RUN IN PLACE.
  fence_benchmark.py            the harness (docstring says v0.1; contents are v0.3-era)
  grace_basin_sim.py            the real basin simulator it drives
  fence_items.jsonl / .json     frozen item corpus, deterministic
  fence_results_v0_full.json    the sealed variant-0 output
  TRIAD_MEMO_*.md               the verification memo
tools/             stdlib-only verifier and reproducer
FINDINGS.md        re-verification results, including two new findings
OPEN_ITEMS.md      the six things this seal does not close
```

## The two new findings

1. **The harness overwrites a sealed artifact** (above). The dangerous version
   isn't the broken seal — that's loud. It's running variant 1, re-sealing
   later for an unrelated reason, and pinning the held-out corpus as the frozen
   one with a valid-looking hash.

2. **The lost-preference gauge isn't missing — it's unreachable.** The memo's
   load-bearing finding was that the only detector for the invisible "leaky"
   regime had been silently dropped. It's actually implemented and load-bearing
   in `grace_basin_sim.py` — it's what defines the leaky regime in `t5_sweep`.
   But `long_feedability` builds a second, divergent basin loop with no decay,
   no depth budget, and no evaporation path, so silent preference loss is
   structurally impossible there. Zero by construction, not by measurement —
   the exact thing `ablation_epistasis_v3` enforces against by unit test in the
   other lineage. Full write-up in [`FINDINGS.md`](FINDINGS.md); it makes the
   Revive larger than plumbing.

## What this does not certify

From the manifest's own `honest_bound`, worth repeating up front:

- **Not** that any real model meets the bar. None has run.
- **Not** that the product works for real owners. No pilot.
- **Not** that the leaky regime is instrumented. See finding 2.

## License

Business Source License 1.1. Licensor: Soulshine. Non-production use is free; production use requires a commercial license from the Licensor. On 2030-12-25 the work converts to the Apache License, Version 2.0. Copies published before 2026-12-25 remain available under Apache-2.0 as published.
See [`LICENSE`](LICENSE), [`NOTICE`](NOTICE), and
[`LICENSE.md`](LICENSE.md). Soulshine holds copyright. The sealed files under
`seal/2026-07-02/` are unchanged (no in-file headers).
