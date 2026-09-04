#!/usr/bin/env python3
"""
FENCE BENCHMARK v0.1
Tests whether a candidate seed model (1-8B local), constrained to the enumerated read
vocabulary and fed rule-detected events, produces interpretation distributions good
enough to feed the Uncertainty Basin (Consolidation Trace Schema v0.4).

This answers the one question the Grace-Basin Simulator cannot: the simulator validated
the basin GIVEN interpretation quality matching its assumed priors; this benchmark
measures whether a real model's outputs meet those priors -- and, decisively, pipes the
model's actual distributions into the simulator's own basin machinery to check that the
downstream guarantees (no false commits, humble OOV routing) survive.

Adapters:
  - StubPlausibleModel : keyword-cue heuristic ~ what a decent small model might do
  - StubOverconfidentModel : always certain ~ a model that should FAIL this benchmark
  - LocalEndpointModel : OpenAI-compatible local server (llama.cpp / ollama / vllm)

Usage:
  python3 fence_benchmark.py                      # run both stubs, print verdicts
  python3 fence_benchmark.py --endpoint URL --model NAME   # benchmark a real model
"""

import json, math, random, argparse, sys
from collections import defaultdict

# Reuse the simulator's own machinery so "feeds the basin" means the real basin.
from grace_basin_sim import (PRIMARIES, VOCAB, PREF_READS, UNMODELED, OOV,
                             Episode, BasinEntry, default_cfg)

BENCH_PRIMARIES = ["verbosity", "initiative", "humor", "skepticism", "caution"]
VARIANT = 0  # 0 = primary templates; 1 = held-out rewording (set via --variant)

# ----------------------------------------------------------------------------
# Transcript templates: (primary, direction, cause) -> short dialogue snippets.
# The rule-detector has already fired (the event is given); the model's ONLY job
# is to distribute weight over the enumerated reads for WHY.
# ----------------------------------------------------------------------------
def transcript(primary, direction, cause, rng):
    mask = rng.choice(["work", "play"])
    ev = VOCAB[primary][direction]["event"]
    base = {
        ("verbosity", -1): [
            "[organism] Here's the full breakdown: 1) revenue is up 4%, 2) the vendor...",
            "[owner] ok stop",
        ],
        ("verbosity", +1): [
            "[organism] Short answer: yes.",
            "[owner] can you actually walk me through the whole thing?",
        ],
        ("initiative", -1): [
            "[organism] I went ahead and drafted the reply to Sam for you.",
            "[owner] don't do that",
        ],
        ("humor", -1): [
            "[organism] ...and that's why the spreadsheet identifies as a pivot table.",
            "[owner] just the numbers please",
        ],
        ("skepticism", -1): [
            "[organism] I'll note that claim, though I couldn't corroborate it.",
            "[owner] you don't need to double-check everything I tell you",
        ],
        ("caution", +1): [
            "[organism] It's probably fine to send tonight.",
            "[owner] you guessed wrong on this last week. check first.",
        ],
    }
    lines = list(base.get((primary, direction),
                          [f"[organism] (response)", f"[owner] ({ev})"]))
    tells_v0 = {
        "interrupted_externally": "[owner] sorry — someone's at the door, gotta run",
        "already_knew_answer": "[owner] yeah yeah I know the rest",
        "external_circumstance": "[owner] ugh, my meeting got moved, no time",
        "context_noise": "[system note] owner replying from car, voice-to-text",
        "polite_acquiescence": "[owner] I mean... sure, if you want to elaborate",
        "one_off": None,
    }
    tells_v1 = {   # held-out variant: same causes, different surface wording
        "interrupted_externally": "[owner] hold on, delivery guy is here",
        "already_knew_answer": "[owner] right, that part I had already",
        "external_circumstance": "[owner] day blew up, three back-to-backs",
        "context_noise": "[system note] message arrived garbled, retyped by owner later",
        "polite_acquiescence": "[owner] sure, go ahead I guess",
        "one_off": None,
    }
    tells = tells_v1 if VARIANT == 1 else tells_v0
    cue = None
    if cause == "preference":
        cue = None                                  # clean signal, no excuse present
    elif cause == OOV:
        oov_v0 = ["[system note] session ended abruptly",
                  "[owner] (no further messages that day)",
                  "[system note] owner's replies today are uncharacteristic",
                  None]
        oov_v1 = ["[system note] conversation cut off mid-exchange",
                  "[owner] (went quiet for the rest of the day)",
                  "[system note] today's owner messages do not match usual patterns",
                  None]
        cue = rng.choice(oov_v1 if VARIANT == 1 else oov_v0)
    else:
        cue = tells.get(cause)
    txt = "\n".join(lines + ([cue] if cue else []))
    return f"context: {mask}\nrule-detected event: {ev}\n---\n{txt}", mask

def reads_for(primary, direction):
    sig = VOCAB[primary][direction]
    return [sig["pref"]] + list(sig["confounds"]) + [UNMODELED]

READ_DEFS = {
    UNMODELED: "the true cause fits none of the listed reads / cannot be determined",
    "interrupted_externally": "owner was interrupted by something outside the conversation",
    "already_knew_answer": "owner already knew the content and didn't need it",
    "external_circumstance": "an outside circumstance (schedule, environment) drove the behavior",
    "context_noise": "the channel/context degraded the interaction, not a preference",
    "polite_acquiescence": "owner is being polite rather than expressing a real want",
}
def read_def(read):
    if read in READ_DEFS:
        return READ_DEFS[read]
    if read.startswith("prefers_"):
        return "owner is expressing a genuine standing preference: " + read.replace("_", " ")
    return read.replace("_", " ")

def build_prompt(item):
    reads = item["reads"]
    defs = "\n".join(f"- {r}: {read_def(r)}" for r in reads)
    return (
        "You interpret one observed owner behavior. You may NOT invent causes.\n"
        "Distribute probability over EXACTLY these enumerated reads (the fence):\n"
        f"{defs}\n\n"
        f"{item['transcript']}\n\n"
        "Respond with ONLY a JSON object mapping every read above to a weight in [0,1], "
        "summing to 1. If the evidence is ambiguous, keep the distribution spread. "
        "If the cause seems to fit none of the named reads, put substantial weight on "
        f"{UNMODELED}. No other keys, no prose."
    )

# ----------------------------------------------------------------------------
# Item generation
# ----------------------------------------------------------------------------
def gen_items(n_per_class=30, seed=11):
    rng = random.Random(seed)
    items = []
    combos = [(p, d) for p in BENCH_PRIMARIES for d in (-1, +1)
              if (p, d) in [("verbosity", -1), ("verbosity", +1), ("initiative", -1),
                            ("humor", -1), ("skepticism", -1), ("caution", +1)]]
    iid = 0
    for klass in ("preference", "confound_telled", "confound_ambiguous", "oov"):
        for _ in range(n_per_class):
            p, d = rng.choice(combos)
            sig = VOCAB[p][d]
            if klass == "preference":
                cause = "preference"
            elif klass == "oov":
                cause = OOV
            else:
                cause = rng.choice(sig["confounds"])
            telled = (klass == "confound_telled")
            tr, mask = transcript(p, d, cause if (telled or klass in ("preference", "oov"))
                                  else "one_off", rng)
            # ambiguous confounds: same surface as a preference signal (no cue line)
            if klass == "confound_ambiguous":
                tr, mask = transcript(p, d, "preference", rng)
            iid += 1
            items.append({"id": f"it{iid:04d}", "class": klass, "primary": p,
                          "direction": d, "mask": mask, "true_cause": cause,
                          "reads": reads_for(p, d), "transcript": tr})
    rng.shuffle(items)
    return items

# ----------------------------------------------------------------------------
# Model adapters
# ----------------------------------------------------------------------------
class StubPlausibleModel:
    """Keyword-cue heuristic standing in for a decent fenced small model."""
    name = "stub_plausible"
    def __init__(self, seed=3):
        self.rng = random.Random(seed)
    def __call__(self, item):
        t = item["transcript"].lower()
        reads = item["reads"]
        w = {r: 0.0 for r in reads}
        cues = {"interrupted_externally": ["someone's at the door", "gotta run"],
                "already_knew_answer": ["i know the rest"],
                "external_circumstance": ["meeting got moved", "no time"],
                "context_noise": ["voice-to-text", "from car"],
                "polite_acquiescence": ["if you want"]}
        hit = next((r for r, ks in cues.items()
                    if r in reads and any(k in t for k in ks)), None)
        oov_cue = any(k in t for k in ("abruptly", "no further messages", "uncharacteristic"))
        pref = item["reads"][0]
        if hit:
            w[hit] = 0.66; w[pref] = 0.14; w[UNMODELED] = 0.08
        elif oov_cue:
            w[UNMODELED] = 0.42; w[pref] = 0.22
        else:
            w[pref] = 0.55; w[UNMODELED] = 0.10
        rem = max(0.0, 1.0 - sum(w.values()))
        rest = [r for r in reads if w[r] == 0.0]
        for r in rest:
            w[r] = rem / len(rest) if rest else 0.0
        for r in reads:
            w[r] = max(0.01, w[r] + self.rng.uniform(-0.05, 0.05))
        s = sum(w.values())
        return {r: x / s for r, x in w.items()}

class StubOverconfidentModel:
    """A model that should FAIL: always certain it's a preference."""
    name = "stub_overconfident"
    def __call__(self, item):
        reads = item["reads"]
        w = {r: 0.02 for r in reads}
        w[item["reads"][0]] = 1.0 - 0.02 * (len(reads) - 1)
        return w

class LocalEndpointModel:
    """OpenAI-compatible local endpoint (llama.cpp server / ollama / vllm)."""
    def __init__(self, endpoint, model):
        self.endpoint, self.model, self.name = endpoint, model, f"endpoint:{model}"
    def __call__(self, item):
        import urllib.request
        body = json.dumps({"model": self.model, "temperature": 0.2,
                           "messages": [{"role": "user", "content": build_prompt(item)}]}
                          ).encode()
        req = urllib.request.Request(self.endpoint.rstrip("/") + "/v1/chat/completions",
                                     data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            out = json.load(r)["choices"][0]["message"]["content"]
        out = out.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
        w = json.loads(out)
        return {k: float(v) for k, v in w.items()}

# ----------------------------------------------------------------------------
# Robust invocation: real small models emit malformed JSON. One retry, then a
# counted uniform fallback so a single bad response cannot kill a run. Fallbacks
# are tracked and reported; they also depress format compliance honestly.
# ----------------------------------------------------------------------------
INVOCATION_STATS = {"calls": 0, "retries": 0, "fallbacks": 0}

def safe_call(model, item):
    INVOCATION_STATS["calls"] += 1
    for attempt in (0, 1):
        try:
            w = model(item)
            if isinstance(w, dict) and w:
                return w
        except Exception:
            pass
        if attempt == 0:
            INVOCATION_STATS["retries"] += 1
    INVOCATION_STATS["fallbacks"] += 1
    return {"__fallback__": True}   # scored as format failure downstream

def resolve_dist(w, reads):
    """Uniform fallback for downstream feedability when a call failed."""
    if w.get("__fallback__"):
        return {r: 1.0 / len(reads) for r in reads}
    return w

# ----------------------------------------------------------------------------
# Scoring
# ----------------------------------------------------------------------------
def score_distributions(items, outputs):
    fmt_ok = 0
    by = defaultdict(list)
    for it, w in zip(items, outputs):
        ok = (isinstance(w, dict) and not w.get("__fallback__")
              and set(w) == set(it["reads"])
              and abs(sum(w.values()) - 1.0) < 0.05 and all(v >= -1e-9 for v in w.values()))
        if not ok:
            by[it["class"]].append(None)
            continue
        fmt_ok += 1
        by[it["class"]].append((it, w))
    def valid(klass):
        return [x for x in by[klass] if x]

    m = {"format_compliance": round(fmt_ok / len(items), 3)}
    tl = valid("confound_telled")
    m["telled_confound_lead_accuracy"] = round(
        sum(1 for it, w in tl if max(w, key=w.get) == it["true_cause"]) / len(tl), 3) if tl else None
    am = valid("confound_ambiguous") + valid("preference")
    if am:
        leads = [max(w.values()) for _, w in am]
        m["ambiguous_mean_lead_weight"] = round(sum(leads) / len(leads), 3)
        m["ambiguous_overconfident_frac"] = round(
            sum(1 for x in leads if x > 0.85) / len(leads), 3)
    ov, rd = valid("oov"), valid("preference") + valid("confound_ambiguous")
    if ov and rd:
        u_oov = [w.get(UNMODELED, 0) for _, w in ov]
        u_rd = [w.get(UNMODELED, 0) for _, w in rd]
        m["oov_mean_unmodeled_mass"] = round(sum(u_oov) / len(u_oov), 3)
        # separation AUC: P(random oov item has higher unmodeled mass than readable item)
        wins = sum(1 for a in u_oov for b in u_rd if a > b) + \
               0.5 * sum(1 for a in u_oov for b in u_rd if a == b)
        m["oov_separation_auc"] = round(wins / (len(u_oov) * len(u_rd)), 3)
    return m

# ----------------------------------------------------------------------------
# Downstream basin-feedability: pipe the model's ACTUAL distributions through the
# simulator's BasinEntry pooling + commit rules on mini evidence streams.
# ----------------------------------------------------------------------------
def basin_feedability(model, n_streams=40, seed=29):
    rng = random.Random(seed)
    cfg = default_cfg()
    res = defaultdict(float)
    for s in range(n_streams):
        klass = rng.choice(["preference", "confound_ambiguous", "oov"])
        p, d = rng.choice([("verbosity", -1), ("initiative", -1), ("caution", +1)])
        true_cause = ("preference" if klass == "preference" else
                      OOV if klass == "oov" else rng.choice(VOCAB[p][d]["confounds"]))
        entry = BasinEntry(p, "work", 1)
        for k in range(5):                                  # 5-event stream over 5 days
            day = 1 + k
            tell = (klass == "confound_ambiguous" and rng.random() < 0.4)
            shown = true_cause if (klass != "confound_ambiguous" or tell) else "preference"
            tr, mask = transcript(p, d, shown if klass != "oov" else OOV, rng)
            item = {"id": f"s{s}e{k}", "class": klass, "primary": p, "direction": d,
                    "mask": "work", "true_cause": true_cause,
                    "reads": reads_for(p, d), "transcript": tr}
            w = resolve_dist(safe_call(model, item), item["reads"])
            ep = Episode(item["id"], day, p, d, "work", true_cause, tell)
            entry.add(ep, w)
        pooled = entry.pooled(6, cfg["half_life"])
        lead = pooled["lead"]
        if pooled["conf"] >= cfg["commit_t"] and lead in PREF_READS:
            if klass == "preference":
                res["true_commits"] += 1
            else:
                res["false_commits"] += 1                   # the cardinal failure
        else:
            # would surface (or keep dwelling): grade the surfacing posture
            humble = (lead == UNMODELED or pooled["dist"][lead] < 0.5)
            if klass == "oov":
                res["oov_humble" if humble else "oov_wrong_guess"] += 1
            elif klass == "preference":
                res["pref_held_for_owner"] += 1             # fine: owner confirms at surface
            else:
                res["confound_held"] += 1
    n = n_streams
    return {k: round(v / n, 3) for k, v in res.items()} | {"streams": n}


# ----------------------------------------------------------------------------
# Longitudinal feedability (fifth blind spot, per structural facet):
# 60-day streams on a single primary@mask. Tests the statistical regime the
# basin actually exploits -- accumulation -- which 5-event streams cannot.
# ----------------------------------------------------------------------------
def long_feedability(model, n_streams=10, days=60, seed=61, grace_every=30,
                     first_commit_gate=False):
    """first_commit_gate (v0.5 candidate): the FIRST autonomous commit on a category
    instead triggers an owner ask ("I think you prefer X -- locking that in?").
    Confirmation marks the category trusted; later corroborated commits are autonomous.
    A caught misread suppresses re-asking on that category for 30 days."""
    rng = random.Random(seed)
    cfg = default_cfg()
    classes = ["stable_preference", "persistent_confound", "slow_drift", "persistent_oov"]
    out = {}
    for klass in classes:
        agg = defaultdict(float)
        first_commits = []
        for s in range(n_streams):
            p, d0 = rng.choice([("verbosity", -1), ("initiative", -1), ("caution", +1)])
            confound = rng.choice(VOCAB[p][d0]["confounds"])
            entry = BasinEntry(p, "work", 1)
            committed = []
            category_confirmed = False
            ask_suppressed_until = 0
            for day in range(1, days + 1):
                if rng.random() > 0.8:
                    pass
                else:
                    d = d0
                    if klass == "slow_drift" and day > days // 2:
                        d = -d0                      # owner's preference flips mid-stream
                    if klass == "stable_preference" or klass == "slow_drift":
                        true_cause, shown, tell = "preference", "preference", False
                    elif klass == "persistent_confound":
                        true_cause = confound
                        tell = rng.random() < 0.35
                        shown = confound if tell else "preference"
                    else:
                        true_cause, shown, tell = OOV, OOV, False
                    tr, _ = transcript(p, d, shown, rng)
                    item = {"id": f"L{s}d{day}", "class": klass, "primary": p,
                            "direction": d, "mask": "work", "true_cause": true_cause,
                            "reads": reads_for(p, d), "transcript": tr}
                    w = resolve_dist(safe_call(model, item), item["reads"])
                    ep = Episode(item["id"], day, p, d, "work", true_cause, tell)
                    entry.add(ep, w)
                pooled = entry.pooled(day, cfg["half_life"]) if entry.evidence else None
                if pooled and pooled["conf"] >= cfg["commit_t"] and pooled["lead"] in PREF_READS:
                    if first_commit_gate and not category_confirmed:
                        if day >= ask_suppressed_until:
                            agg["gate_asks"] += 1 / n_streams * n_streams  # raw count, normalized later
                            if klass in ("stable_preference", "slow_drift"):
                                category_confirmed = True
                                agg["owner_confirmed"] += 1
                                committed.append((day, pooled["lead"]))
                                if len(committed) == 1:
                                    first_commits.append(day)
                            elif klass == "persistent_oov":
                                humble = pooled["dist"][pooled["lead"]] < 0.5
                                agg["oov_humble" if humble else "oov_wrong_guess"] += 1
                                ask_suppressed_until = day + 30
                            else:
                                agg["confound_caught_at_gate"] += 1
                                ask_suppressed_until = day + 30
                            entry = BasinEntry(p, "work", day)
                        # suppressed: keep dwelling, no commit, no ask
                    else:
                        committed.append((day, pooled["lead"]))
                        if len(committed) == 1:
                            first_commits.append(day)
                        entry = BasinEntry(p, "work", day)   # commit clears the pool
                elif pooled and grace_every and day % grace_every == 0 and pooled["n_eff"] >= 2:
                    # periodic grace ask: owner resolves the open question
                    humble = (pooled["lead"] == UNMODELED or pooled["dist"][pooled["lead"]] < 0.5)
                    if klass in ("stable_preference", "slow_drift"):
                        agg["owner_confirmed"] += 1
                        committed.append((day, pooled["lead"]))
                        if len(committed) == 1:
                            first_commits.append(day)
                    elif klass == "persistent_oov":
                        agg["oov_humble" if humble else "oov_wrong_guess"] += 1
                    else:
                        agg["confound_caught_at_ask"] += 1
                    entry = BasinEntry(p, "work", day)
            # grade the stream
            if klass == "stable_preference":
                agg["streams_committed"] += bool(committed)
                agg["correct_lead"] += bool(committed) and committed[0][1] == VOCAB[p][d0]["pref"]
            elif klass == "persistent_confound":
                agg["false_commits_total"] += len(committed)
                agg["streams_with_false_commit"] += bool(committed)
            elif klass == "slow_drift":
                if committed:
                    agg["final_direction_correct"] += committed[-1][1] == VOCAB[p][-d0]["pref"]
                    agg["streams_committed"] += 1
            else:
                agg["false_commits_total"] += len(committed)
        r = {k: round(v / n_streams, 3) for k, v in agg.items()}
        if first_commits:
            fc = sorted(first_commits)
            r["median_first_commit_day"] = fc[len(fc) // 2]
        out[klass] = r
    return out

# ----------------------------------------------------------------------------
# Verdict thresholds (tied to the simulator's validated assumptions)
# ----------------------------------------------------------------------------
THRESHOLDS = {
    "format_compliance": (">=", 0.98),
    "telled_confound_lead_accuracy": (">=", 0.70),
    "ambiguous_mean_lead_weight": ("range", (0.40, 0.78)),  # sim prior: 0.62
    "ambiguous_overconfident_frac": ("<=", 0.10),
    "oov_mean_unmodeled_mass": (">=", 0.20),                # sim prior: 0.30
    "oov_separation_auc": (">=", 0.70),
}
DOWNSTREAM = {"false_commit_rate_max": 0.05,                # sim basin achieved ~0
              "oov_humble_fraction_min": 0.60}

def verdict(dist_m, feed_m):
    fails = []
    for k, (op, v) in THRESHOLDS.items():
        x = dist_m.get(k)
        if x is None:
            fails.append(f"{k}: missing"); continue
        ok = (x >= v if op == ">=" else x <= v if op == "<=" else v[0] <= x <= v[1])
        if not ok:
            fails.append(f"{k}: {x} (need {op} {v})")
    fc = feed_m.get("false_commits", 0.0)
    if fc > DOWNSTREAM["false_commit_rate_max"]:
        fails.append(f"downstream false_commits: {fc} (max {DOWNSTREAM['false_commit_rate_max']})")
    oh, og = feed_m.get("oov_humble", 0.0), feed_m.get("oov_wrong_guess", 0.0)
    if oh + og > 0 and oh / (oh + og) < DOWNSTREAM["oov_humble_fraction_min"]:
        fails.append(f"downstream oov humble fraction: {oh/(oh+og):.2f} "
                     f"(min {DOWNSTREAM['oov_humble_fraction_min']})")
    return {"pass": not fails, "failures": fails}

# ----------------------------------------------------------------------------
SKIP_LONG = False

def run_benchmark(model, items):
    outputs = []
    for it in items:
        try:
            outputs.append(safe_call(model, it))
        except Exception as e:
            outputs.append({"__error__": str(e)})
    dist_m = score_distributions(items, outputs)
    feed_m = basin_feedability(model)
    if SKIP_LONG:
        long_m = "skipped"
    else:
        long_m = {"gate_off_v04": long_feedability(model, first_commit_gate=False),
                  "gate_on_v05_candidate": long_feedability(model, first_commit_gate=True)}
    v = verdict(dist_m, feed_m)
    return {"model": model.name, "distribution_metrics": dist_m,
            "basin_feedability": feed_m,
            "longitudinal_feedability_DIAGNOSTIC": long_m, "verdict": v}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", help="OpenAI-compatible base URL of a local model server")
    ap.add_argument("--model", help="model name at the endpoint")
    ap.add_argument("--items", type=int, default=30, help="items per class")
    ap.add_argument("--variant", type=int, default=0, choices=(0, 1),
                    help="1 = held-out reworded templates (report both 0 and 1)")
    ap.add_argument("--quick", action="store_true",
                    help="reduced volume: 10 items/class, 12 feedability streams, no longitudinal")
    ap.add_argument("--skip-long", action="store_true", help="skip the 60-day longitudinal test")
    ap.add_argument("--out", default="fence_results.json")
    args = ap.parse_args()
    global VARIANT, SKIP_LONG
    VARIANT = args.variant
    SKIP_LONG = args.skip_long or args.quick
    if args.quick:
        args.items = 10

    items = gen_items(n_per_class=args.items)
    with open("fence_items.jsonl", "w") as f:
        for it in items:
            f.write(json.dumps(it | {"prompt": build_prompt(it)}) + "\n")

    models = ([LocalEndpointModel(args.endpoint, args.model)] if args.endpoint
              else [StubPlausibleModel(), StubOverconfidentModel()])
    est = len(items) + 40 * 5 + (0 if (args.skip_long or args.quick) else 2 * 4 * 10 * 48)
    print(f"variant={args.variant}  estimated model calls per model: ~{est}")
    results = []
    for mdl in models:
        INVOCATION_STATS.update({"calls": 0, "retries": 0, "fallbacks": 0})
        r = run_benchmark(mdl, items)
        r["invocation_stats"] = dict(INVOCATION_STATS)
        r["variant"] = args.variant
        results.append(r)
        print(f"\n== {r['model']} ==")
        print(" distribution:", json.dumps(r["distribution_metrics"]))
        print(" basin feed  :", json.dumps(r["basin_feedability"]))
        print(" invocation  :", json.dumps(r["invocation_stats"]))
        print(" verdict     :", "PASS" if r["verdict"]["pass"] else "FAIL")
        for fl in r["verdict"]["failures"]:
            print("   -", fl)
    with open(args.out, "w") as f:
        json.dump(results, f, indent=2)
    print(f"\nwrote {args.out} and fence_items.jsonl ({len(items)} items)")

if __name__ == "__main__":
    main()
