# Open items

The four items the manifest declares **not closed** by this seal, plus the two
from re-verification. Append-only: check boxes and date them, don't delete rows.

---

## 1. Zero real models have run — BLOCKING

> *"ZERO real models have run behind the fence. Harness is verified;
> evaluation is not. Requires owner hardware (Ollama, real pulls). No code
> closes this."* — manifest

Everything in the seal is stub behavior. The harness is complete, calibrated,
and now independently recomputed, but a harness is not an evaluation until
real-weight JSONs exist. The bright line from the June record is the
conductor's own: **real weights → real JSONs.**

The run kit's per-model protocol is ready as written: quick screen → full
variant 0 → full variant 1, returning result JSONs plus `invocation_stats`.
`fence_benchmark.py --endpoint URL --model NAME` is the entry point.

- [ ] Run against the four candidate model classes. Date: ______

## 2. Prediction ledger rows still `awaiting` — DO THIS FIRST

Claude-facet predictions are locked (registered June 2026, before any run).
**Grok, ChatGPT, and conductor rows still read `awaiting`.**

The ledger is append-only. Rows filled after the first run are not
predictions, and the surprise-registry evidence is void for those facets to
that extent. This is a one-sitting task and it gates item 1 — once a model
runs, the window is closed permanently.

- [ ] Grok row filled. Date: ______
- [ ] ChatGPT row filled. Date: ______
- [ ] Conductor row filled. Date: ______
- [ ] Confirmed all three predate the first `ollama pull`. Date: ______

Claude-facet predictions on record, for scoring later: no model under 4B
passes both variants unmodified; at least one 7B-class model passes variant 0
fully; variant-0-to-1 gap under 15% relative for real models; first metric to
break for instruct-tuned small models is `ambiguous_overconfident_frac`, with
`oov_mean_unmodeled_mass` second; qwen2.5:7b is 60/40 PASS. Cross-cutting: OOV
behavior may improve if the humility instruction moves to the END of the
prompt — test that single change before condemning any model on OOV mass.

## 3. Lost-preference gauge — Revive or Drop-with-reason

The memo's load-bearing finding. **Re-verification changed its shape** — see
`FINDINGS.md`, new finding 2. Short version: the gauge is implemented and
load-bearing in `grace_basin_sim.py` (it is what defines the leaky regime in
`t5_sweep`), but `fence_benchmark.py`'s `long_feedability` builds a second,
divergent basin loop with no decay, no depth budget, and no evaporation path.
Silent preference loss is structurally impossible there, so it reads zero by
construction.

A silent disappearance is not one of the three permitted fates.

- [ ] **Revive** — preferably by driving a real `Organism` in
      `long_feedability` rather than adding evaporation to the mini-loop, which
      also removes the divergent second basin. Acceptance test as the memo
      specifies: fails if a leaky-regime stream reports calm while preferences
      evaporate. Date: ______
- [ ] **or Drop-with-reason**, in writing, stating why the only detector for an
      admittedly-invisible failure mode is not needed. Date: ______

## 4. Provenance cleanup

- [ ] Bump the harness version string — docstring says `v0.1`, contents are
      v0.3-era (`long_feedability`, `first_commit_gate`, variant-1 templates).
      Better: one version constant the spec and harness both read. Date: ______
- [ ] Regenerate the spec table from the shipped harness. Two figures were
      carried over from an earlier build: streams-with-false-commit
      **80% → 70.0%**, persistent-OOV false commits **0.6 → 0.400**. Both spec
      numbers overstate the disease, which is the honest direction, but the
      spec and the shipped harness are not the same artifact. Date: ______
- [ ] Regenerate paper Fig 1 against the ablation baseline (4.35), or caption
      it explicitly as the naive comparison (4.6 / ~35 misreads) and show the
      ablation figure alongside. The June-27 inconsistency is one
      un-regenerated figure, not rounding. Date: ______
- [ ] Reconcile basin depth default: simulator ships **1.0** (validated,
      healthy band), Consolidation Trace Schema v0.2 §B sketches **0.7**, which
      the phase diagram places toward the chatter/leak boundary. Either move
      the schema to 1.0 or state why the productized default should sit in a
      worse regime. Date: ______

---

## From re-verification (2026-09-01)

## 5. Harness overwrites a sealed artifact

`fence_benchmark.py` writes `fence_items.jsonl` to its working directory,
hardcoded. One `--variant 1` run inside the seal directory silently replaces
the sealed variant-0 corpus. Mitigated in this repo (scratch-dir reproduction,
CI seal check, targeted hint in the verifier); not fixed upstream.

- [ ] Add `--items-out`, or refuse to overwrite an existing file with different
      content. Date: ______

## 6. Two divergent basin implementations

`long_feedability` reimplements basin dynamics instead of driving
`grace_basin_sim.Organism`. Beyond blocking item 3, this means the harness
validates a basin that is not the basin the simulator validates. Resolving item
3 via option (a) closes this at the same time.

- [ ] Decide whether the divergence is intentional; if not, unify. Date: ______
