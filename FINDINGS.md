# Findings from re-verification

Independent re-run of the sealed harness, 2026-09-01. Everything in the memo
that could be checked by execution was checked by execution.

`python3 tools/reproduce.py` — exit 0.

## Confirmed

Every quantitative claim in the memo reproduces exactly:

- **`fence_results_v0_full.json` re-derives byte-identically.** Not just the
  metrics — the whole file, same SHA-256 (`f755065b…`). The harness is
  genuinely deterministic.
- **`fence_items.jsonl` regenerates byte-identically** (`224e7b7c…`). The item
  corpus is honestly hash-pinnable, as §1 claims.
- **Stub calibration** (§1.1): plausible PASS, overconfident FAIL on all six
  axes plus downstream. The benchmark can pass things and fail things.
- **Variant-1 trap** (§1.2): telled accuracy 1.0 → 0.0, OOV mass 0.352 →
  0.096, AUC 0.875 → 0.465, false commits 0.0 → 0.425. The keyword stub
  collapses exactly as recorded.
- **Gate finding** (§1.3): persistent-confound false commits 1.800 → 0.000,
  median first false-commit day 11, persistent-OOV 0.400 → 0.000. Reproduced
  to three decimals.
- **§2.1**: docstring reads `FENCE BENCHMARK v0.1`; file contains
  `long_feedability` (v0.2), `first_commit_gate` (v0.5-candidate), and the
  variant-1 templates (v0.3). Confirmed.
- **§2.4**: `default_cfg()` ships `depth_total=1.0, half_life=14,
  commit_t=0.78, conf_floor=0.35`. Confirmed.
- **§2.2 deviations**: `streams_with_false_commit = 0.7` (spec says 0.80) and
  persistent-OOV `false_commits_total = 0.400` (spec says 0.6). Both confirmed
  as shipped-code values.

This is the strongest of the three sealed packages in the series, and it is
strong for a structural reason: the harness, its dependency, and the corpus all
ship together, so the claims are recomputable rather than merely attested.

## New finding 1 — the harness silently overwrites a sealed artifact

**Severity: high. Reproduced.**

`fence_benchmark.py` writes `fence_items.jsonl` to its **current working
directory**, hardcoded, on every run, with no flag to redirect it:

```python
items = gen_items(n_per_class=args.items)
with open("fence_items.jsonl", "w") as f:
```

`fence_items.jsonl` is also a **sealed, hash-pinned artifact** in this package.
So running the harness inside the seal directory rewrites the thing the seal
is pinning.

For variant 0 this is invisible — the regeneration is deterministic, so the
hash comes back the same. For variant 1 it is not:

```
sealed (variant 0):  224e7b7c1afeb9b6ea54e62fbf2178f98434ed7fd40a851068f505b36d8af912
after --variant 1:   b6be96a2464324bdb0e7b6ee8f6b77eeb8521fb5e19e4c7253c0c9cbfb721205
```

One `--variant 1` run in the wrong directory replaces the sealed corpus with a
different corpus under the same filename, and nothing warns. The failure mode
that matters is not the broken seal — a broken seal is loud, and
`verify_seal.py` catches it. It is the quiet version: run variant 1, re-seal
later for an unrelated reason, and the manifest now pins a "frozen item corpus"
that is the held-out variant, with a valid-looking hash and no trace of the
substitution.

This is the same disease as the memo's own §3 — an artifact changing state with
no instrument pointed at it — expressed at the file-system layer instead of the
metric layer.

Mitigations in this repository:

- `tools/reproduce.py` copies to a scratch directory and never runs in place.
- `tools/verify_seal.py` prints an explicit hint when `fence_items.jsonl` is
  the mismatching file.
- CI runs the seal check on every push, so a clobbered corpus fails the build.

Upstream fix, when the harness is next touched: add `--items-out` defaulting to
something outside the seal directory, or refuse to write if the target exists
with different content.

## New finding 2 — the lost-preference gauge is not missing; it is unreachable

**This sharpens the memo's load-bearing §3, and changes the fix.**

The memo says the lost-preference gauge appears in "no downstream artifact" and
may have been silently dropped. That is not quite right, and the truth is
better news attached to a worse problem.

**It exists, and it is load-bearing, in `grace_basin_sim.py`:**

| line | role |
|---|---|
| 209 | `self.lost_preferences = 0` — "real signals silently evaporated" |
| 306 | incremented on silent forgetting of a real signal |
| 594, 628 | aggregated per-year across seeds |
| 603 | feeds `t5_sweep`'s regime classifier — **`"leaky" if ly > 20`** |
| 637–638 | part of `t6_fragmentation`'s pass criterion |

So the simulator already measures silent preference loss and already uses it to
*name* the leaky regime. The instrument was built.

**It appears zero times in `fence_benchmark.py`.** And it cannot simply be
plumbed through, because of how `long_feedability` is written:

- it never instantiates `Organism`, so `org.lost_preferences` is unreachable;
- it builds its own mini-basin loop from `BasinEntry` directly;
- it reads `cfg["half_life"]` and `cfg["commit_t"]` but **never**
  `evaporate_below`, `depth_total`, or `per_entry_min`;
- entries are only ever reset on commit or on ask. **Nothing decays an entry
  out of existence.**

In the harness's longitudinal model, preference loss cannot occur. It is not
zero-because-measured. It is zero-because-unrepresented.

That is precisely the failure the memo names two ways in §3 — "silence read as
health," and the `ablation_epistasis_v3` parallel that the null *"must be
empirically measured (~0.11), never defined as zero."* The harness's
longitudinal diagnostic defines it as zero by omitting the mechanism.

**Consequence for the fix.** The memo's Revive option — "land the gauge as an
owner-visible readiness field estimated from the decayed-entry log" — is larger
than plumbing. `long_feedability` has no decayed-entry log to estimate from.
Either:

- **(a)** drive a real `Organism` in `long_feedability` so the simulator's own
  decay, depth budget, and evaporation apply and `lost_preferences` becomes
  readable; or
- **(b)** implement depth budgeting and `evaporate_below` in the mini-loop and
  count evaporations directly.

(a) is preferable: it removes a second, divergent basin implementation, which
is itself a liability — the harness currently validates a basin that is not the
basin `grace_basin_sim` validates.

Either way the memo's recommended test — *"fails if a leaky-regime stream
reports calm while preferences evaporate"* — is the right acceptance criterion,
and it is currently unwritable against the shipped harness.

## Nothing here weakens the positive result

The gate finding stands, the trap works, the calibration is real, and the whole
thing recomputes from source. Both new findings are about instrumentation
boundaries, not about the mechanism the paper claims. The memo's §6 already
declines to over-claim; nothing found here requires that section to be walked
back.
