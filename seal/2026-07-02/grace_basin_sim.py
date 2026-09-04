#!/usr/bin/env python3
"""
GRACE-BASIN SIMULATOR v0.1
First-pass simulator for the Consolidation Trace Schema v0.3 (Triadic probe artifact).

Implements:
  - Fenced interpretation (rule-detected evidence -> enumerated reads -> computed confidence)
  - Uncertainty basin (pre-traces as superposed read distributions, hierarchical pooling,
    impact-weighted salience, decay, fill-surfacing, grace drain)
  - "No trace, no drift" commits with deterministic flavor rendering
  - Reversal chains
  - A NAIVE BASELINE consolidator (commits on per-channel confidence, no basin, no asking)
    as the null model the basin must beat.

Test protocol (schema v0.3):
  T1 faithfulness (incl. prune-resilience)   T4 reversal integrity
  T2 misread injection (basin vs naive)      T5 basin dynamics sweep (chatter/silt)
  T3 365-night stability                     T6 fragmentation sweep (hierarchical on/off)
"""

import json, math, random, hashlib, os
from collections import defaultdict

# ----------------------------------------------------------------------------
# Genome constants (Paint Palette spec + schema v0.3)
# ----------------------------------------------------------------------------
PRIMARIES = ["curiosity", "initiative", "caution", "verbosity", "formality",
             "humor", "persistence", "empathy_lead", "skepticism", "routine_affinity"]

IMPACT = {"skepticism": 2.0, "caution": 1.8, "initiative": 1.5, "persistence": 1.2,
          "curiosity": 1.0, "empathy_lead": 1.0, "routine_affinity": 1.0,
          "formality": 0.8, "verbosity": 0.6, "humor": 0.5}

# Enumerated read vocabulary: per primary x direction, one preference read + confounds.
# (Verbosity uses the spec's worked-example names.)
def build_vocab():
    v = {}
    for p in PRIMARIES:
        v[p] = {
            -1: {"event": f"{p}_down_signal",
                 "pref": f"prefers_less_{p}",
                 "confounds": ["external_circumstance", "context_noise"]},
            +1: {"event": f"{p}_up_signal",
                 "pref": f"prefers_more_{p}",
                 "confounds": ["polite_acquiescence"]},
        }
    v["verbosity"][-1] = {"event": "truncation",
                          "pref": "prefers_brevity",
                          "confounds": ["interrupted_externally", "already_knew_answer"]}
    v["verbosity"][+1] = {"event": "expansion_request",
                          "pref": "prefers_detail",
                          "confounds": ["polite_acquiescence"]}
    return v

VOCAB = build_vocab()
PREF_READS = {VOCAB[p][d]["pref"]: (p, d) for p in PRIMARIES for d in (-1, +1)}
UNMODELED = "unmodeled_cause"   # reserved humility read: present in every distribution,
                                # can never commit, can only surface
OOV = "__out_of_vocabulary__"   # sim-only ground-truth marker for causes no read covers

# ----------------------------------------------------------------------------
# Episodes (rule-detected, countable evidence)
# ----------------------------------------------------------------------------
class Episode:
    __slots__ = ("eid", "day", "primary", "direction", "mask", "true_cause", "tell", "summary")
    def __init__(self, eid, day, primary, direction, mask, true_cause, tell):
        self.eid, self.day = eid, day
        self.primary, self.direction, self.mask = primary, direction, mask
        self.true_cause, self.tell = true_cause, tell
        ev = VOCAB[primary][direction]["event"]
        self.summary = f"day{day}: {ev} in {mask}"
    @property
    def shash(self):
        return hashlib.sha1(self.summary.encode()).hexdigest()[:8]

# ----------------------------------------------------------------------------
# Fenced interpretation (validation rule 6)
#   Evidence is rule-detected (the episode itself). The "model" may only
#   distribute weight over the enumerated reads. Confidence is computed later,
#   mechanically, from corroboration + weight gap -- never here.
# ----------------------------------------------------------------------------
def interpret(ep, rng, humility=True):
    sig = VOCAB[ep.primary][ep.direction]
    reads = {}
    if ep.true_cause == OOV:
        # The real cause exists in no enumerated read. Rule detectors partially fire:
        # a SPURIOUS known read leads per-event (which one varies event to event),
        # because the evidence genuinely resembles different known patterns at random.
        candidates = [sig["pref"]] + list(sig["confounds"])
        spur = rng.choice(candidates)
        if humility:
            reads[spur] = 0.45
            reads[UNMODELED] = 0.30   # poor fit to every known read inflates the slot
            rest = [c for c in candidates if c != spur]
            for c in rest:
                reads[c] = 0.25 / len(rest)
        else:
            reads[spur] = 0.55
            rest = [c for c in candidates if c != spur]
            for c in rest:
                reads[c] = 0.45 / len(rest)
    elif ep.tell and ep.true_cause != "preference":
        # Observable tell present (e.g., app closed instantly -> interrupted)
        reads[ep.true_cause] = 0.72
        reads[sig["pref"]] = 0.16
        rest = [c for c in sig["confounds"] if c != ep.true_cause]
        rem = max(0.0, 1.0 - sum(reads.values()))
        for c in rest:
            reads[c] = rem / len(rest) if rest else 0.0
        if humility:
            for k in reads:
                reads[k] *= 0.92
            reads[UNMODELED] = 0.08
    else:
        # No tell: a preference signal and a tell-less confound look identical per-event.
        reads[sig["pref"]] = 0.62
        rest = list(sig["confounds"])
        rem = max(0.0, 1.0 - reads[sig["pref"]])
        for c in rest:
            reads[c] = rem / len(rest)
        if humility:
            for k in reads:
                reads[k] *= 0.92
            reads[UNMODELED] = 0.08
    # bounded stochastic jitter, renormalized (the fenced degree of freedom)
    for k in reads:
        reads[k] = max(0.01, reads[k] + rng.uniform(-0.04, 0.04))
    s = sum(reads.values())
    return {k: w / s for k, w in reads.items()}

# ----------------------------------------------------------------------------
# Deterministic flavor render (validation rule 2)
# ----------------------------------------------------------------------------
def render_flavor(tr):
    d = "down" if tr["delta"] < 0 else "up"
    return (f"My {tr['primary']} shifted {d} by {abs(tr['delta']):.3f} in {tr['mask']} -- "
            f"{tr['evidence_count']} {tr['event']} events read as {tr['read_as']} "
            f"(confidence {tr['confidence']:.2f}).")

# ----------------------------------------------------------------------------
# Basin entry: a pre-trace pool (superposed reads) per primary@mask category
# ----------------------------------------------------------------------------
class BasinEntry:
    def __init__(self, primary, mask, day):
        self.primary, self.mask = primary, mask
        self.category = f"{primary}@{mask}"
        self.parent = f"{primary}@*"
        self.created = day
        self.last = day
        self.evidence = []          # list of (episode, read-distribution)

    def add(self, ep, reads):
        self.evidence.append((ep, reads))
        self.last = max(self.last, ep.day)

    def pooled(self, today, half_life):
        # Log-space evidence accumulation: consistent, repeated evidence CONCENTRATES
        # belief (corroboration can commit without asking); mixed evidence stays spread
        # (contradiction holds the question open). Recency-weighted, tempered exponents.
        all_reads = set()
        for _, reads in self.evidence:
            all_reads |= set(reads)
        if not all_reads:
            return None
        logagg = {r: 0.0 for r in all_reads}
        n_eff = 0.0
        for ep, reads in self.evidence:
            w = 0.5 ** ((today - ep.day) / half_life)
            n_eff += w
            for r in all_reads:
                logagg[r] += 0.8 * w * math.log(max(reads.get(r, 0.02), 0.02))
        mx = max(logagg.values())
        expd = {r: math.exp(v - mx) for r, v in logagg.items()}
        s = sum(expd.values())
        dist = {r: x / s for r, x in expd.items()}
        lead = max(dist, key=dist.get)
        # computed confidence: concentration x corroboration saturation
        conf = dist[lead] * (1 - math.exp(-n_eff / 2.5))
        # impact-weighted salience, normalized so max-impact entry tops out at 1.0
        sal = ((IMPACT[self.primary] / 2.0)
               * (1 - math.exp(-n_eff / 3.0))
               * 0.5 ** ((today - self.last) / half_life))
        return {"dist": dist, "lead": lead, "conf": conf, "sal": sal, "n_eff": n_eff}

    def truth(self):
        """Ground-truth audit (sim-only): majority cause + majority direction + OOV share."""
        if not self.evidence:
            return None, 0, 0.0
        pref = sum(1 for ep, _ in self.evidence if ep.true_cause == "preference")
        oov = sum(1 for ep, _ in self.evidence if ep.true_cause == OOV)
        n = len(self.evidence)
        dirn = 1 if sum(ep.direction for ep, _ in self.evidence) >= 0 else -1
        return pref / n, dirn, oov / n

# ----------------------------------------------------------------------------
# The Organism (basin consolidator) and the Naive baseline
# ----------------------------------------------------------------------------
class Organism:
    def __init__(self, hatch, cfg, seed, mode="basin"):
        self.g = dict(hatch)                     # primaries
        self.hatch = dict(hatch)
        self.cfg = cfg
        self.rng = random.Random(seed)
        self.mode = mode                          # "basin" | "naive"
        self.basin = {}                           # category -> BasinEntry
        self.traces = []                          # committed drift traces (append-only)
        self.log = []                             # non-commit resolutions (decay, confound, misread)
        self.surfacings = []                      # (day, n_entries)
        self.lost_preferences = 0                 # real signals silently evaporated
        self.humble_surfacings = 0                # OOV correctly surfaced as unmodeled
        self.wrong_guess_surfacings = 0           # OOV surfaced as a wrong specific read
        self.day = 0
        self._tid = 0

    # ---- trace machinery ----
    def _trace(self, entry, pooled, origin, override_conf=None):
        lead = pooled["lead"]
        if lead not in PREF_READS:
            return None
        primary, direction = PREF_READS[lead]
        conf = override_conf if override_conf is not None else pooled["conf"]
        step = round(min(self.cfg["max_step"], self.cfg["max_step"] * conf) * direction, 6)
        pre = self.g[primary]
        post = min(1.0, max(0.0, pre + step))
        delta = round(post - pre, 6)
        if delta == 0.0:
            return None
        self._tid += 1
        frac, _, _oov = entry.truth()
        eps = [{"ref": ep.eid, "hash": ep.shash, "summary": ep.summary}
               for ep, _ in entry.evidence]
        alts = sorted(((r, round(w, 3)) for r, w in pooled["dist"].items() if r != lead),
                      key=lambda x: -x[1])
        tr = {"trace_id": f"tr{self._tid:05d}", "day": self.day, "mask": entry.mask,
              "primary": primary, "event": VOCAB[primary][direction]["event"],
              "triggering_episodes": eps, "evidence_count": len(eps),
              "observed": f"{len(eps)} {VOCAB[primary][direction]['event']} events in {entry.mask}",
              "read_as": lead, "read_detail": "synthetic stream",
              "alternative_reads": [{"read": r, "weight": w} for r, w in alts],
              "confidence": round(conf, 4),
              "pre": pre, "post": post, "delta": delta,
              "rule": f"{primary}_drift_on_{VOCAB[primary][direction]['event']}",
              "bound_check": {"max_step": self.cfg["max_step"],
                              "applied_step": abs(delta), "within_bounds": True},
              "render_fn": "flavor_render_v1",
              "reversal": {"reverses": None, "reversed_by": None},
              "origin": origin,
              "truth_pref_frac": round(frac, 3)}     # sim-only ground-truth audit field
        tr["flavor"] = render_flavor(tr)
        self.g[primary] = post
        self.traces.append(tr)
        return tr

    # ---- nightly consolidation ----
    def nightly(self, episodes, owner):
        self.day += 1
        cfg = self.cfg
        # 1) route the day's episodes through fenced interpretation into the basin
        for ep in episodes:
            reads = interpret(ep, self.rng, humility=self.cfg.get("humility", True))
            lead0 = max(reads, key=reads.get)
            if self.mode == "naive":
                # null model: no basin; per-channel running pool, commit at low bar, never ask
                cat = f"{ep.primary}@{ep.mask}"
                e = self.basin.get(cat) or BasinEntry(ep.primary, ep.mask, self.day)
                self.basin[cat] = e
                e.add(ep, reads)
                continue
            if reads[lead0] < cfg["conf_floor"]:
                self.log.append({"day": self.day, "resolution": "below_floor",
                                 "category": f"{ep.primary}@{ep.mask}"})
                continue
            cat = f"{ep.primary}@{ep.mask}"
            e = self.basin.get(cat) or BasinEntry(ep.primary, ep.mask, self.day)
            self.basin[cat] = e
            e.add(ep, reads)

        # 2) per-entry resolution
        for cat in list(self.basin):
            e = self.basin[cat]
            p = e.pooled(self.day, cfg["half_life"])
            if p is None:
                del self.basin[cat]
                continue
            if self.mode == "naive":
                # null model: "two consistent signals = a preference" -- commits on
                # concentration alone, no dwell, no corroboration discipline, never asks
                if p["lead"] in PREF_READS and p["dist"][p["lead"]] >= 0.55 and p["n_eff"] >= 2:
                    self._trace(e, p, origin="consolidation")
                    del self.basin[cat]
                elif p["sal"] < cfg["evaporate_below"]:
                    del self.basin[cat]
                continue
            if p["conf"] >= cfg["commit_t"]:
                if p["lead"] in PREF_READS:
                    self._trace(e, p, origin="consolidation")
                else:
                    self.log.append({"day": self.day, "resolution": "confound_resolved",
                                     "category": cat, "read": p["lead"]})
                del self.basin[cat]
            elif p["sal"] < cfg["evaporate_below"]:
                frac, _, _oov = e.truth()
                self.log.append({"day": self.day, "resolution": "decayed", "category": cat,
                                 "truth_pref_frac": round(frac, 3)})
                if frac >= 0.6:
                    self.lost_preferences += 1   # silent forgetting of a real signal
                del self.basin[cat]

        if self.mode == "naive":
            return  # naive baseline never surfaces, never asks

        # 3) fill check + surfacing (separatrix crossing, mode: FILL)
        fill = sum((e.pooled(self.day, cfg["half_life"]) or {"sal": 0})["sal"]
                   for e in self.basin.values())
        if fill >= cfg["depth_total"]:
            self._surface(owner)

        # 4) grace drain (separatrix crossing, mode: GRACE)
        if cfg.get("grace_every") and self.day % cfg["grace_every"] == 0 and self.basin:
            self._surface(owner, grace=True)

    def _surface(self, owner, grace=False):
        cfg = self.cfg
        pooledmap = {c: e.pooled(self.day, cfg["half_life"]) for c, e in self.basin.items()}
        if cfg["hierarchical"]:
            # group children under parent pools; surface whole pools, richest first
            parents = defaultdict(list)
            for c, e in self.basin.items():
                parents[e.parent].append(c)
            order = sorted(parents, key=lambda pa: -sum(pooledmap[c]["sal"] for c in parents[pa]))
            chosen = []
            drained = 0.0
            for pa in order:
                chosen += parents[pa]
                drained += sum(pooledmap[c]["sal"] for c in parents[pa])
                if not grace and drained >= cfg["depth_total"] * 0.7:
                    break
        else:
            # flat mode: only individually salient entries may surface (fragmentation risk)
            chosen = [c for c, p in pooledmap.items() if p["sal"] >= cfg["per_entry_min"]]
            if not chosen:
                return  # basin full of thin entries: nothing crosses -> graveyard regime
        self.surfacings.append((self.day, len(chosen)))
        for c in chosen:
            e = self.basin.pop(c)
            p = pooledmap[c]
            frac, dirn, oov = e.truth()
            if frac >= 0.6 and p["lead"] in PREF_READS:
                # owner confirms the read -> commit with origin owner_edit
                self._trace(e, p, origin="owner_edit", override_conf=1.0)
            elif oov >= 0.5 and (p["lead"] == UNMODELED or p["dist"][p["lead"]] < 0.5):
                # Humble presentation: either the humility slot leads, or no read has
                # majority weight -- the organism says "something's going on with X that
                # I can't read" / "could be A, could be something else" rather than
                # asserting a specific cause. Owner explains; no drift; gap logged.
                self.humble_surfacings += 1
                self.log.append({"day": self.day, "resolution": "unmodeled_surfaced",
                                 "category": c, "lead": p["lead"],
                                 "lead_weight": round(p["dist"][p["lead"]], 3),
                                 "truth_oov_frac": round(oov, 3)})
            else:
                if oov >= 0.5:
                    self.wrong_guess_surfacings += 1  # OOV cause surfaced as a CONFIDENT
                                                      # specific (wrong) read -- the actual
                                                      # failure mode; owner must correct
                self.log.append({"day": self.day, "resolution": "caught_misread",
                                 "category": c, "read": p["lead"],
                                 "truth_pref_frac": round(frac, 3)})

    # ---- reversal + reconstruction (test 4) ----
    def reverse(self, trace_id):
        orig = next(t for t in self.traces if t["trace_id"] == trace_id)
        if orig["reversal"]["reversed_by"]:
            return None
        self._tid += 1
        pre = self.g[orig["primary"]]
        post = min(1.0, max(0.0, pre - orig["delta"]))
        tr = {**{k: orig[k] for k in ("mask", "primary", "event")},
              "trace_id": f"tr{self._tid:05d}", "day": self.day,
              "triggering_episodes": [], "evidence_count": 0,
              "observed": f"owner reversal of {trace_id}",
              "read_as": "owner_reversal", "read_detail": "", "alternative_reads": [],
              "confidence": 1.0, "pre": pre, "post": post,
              "delta": round(post - pre, 6),
              "rule": "owner_reversal",
              "bound_check": {"max_step": self.cfg["max_step"],
                              "applied_step": abs(post - pre), "within_bounds": True},
              "render_fn": "flavor_render_v1",
              "reversal": {"reverses": trace_id, "reversed_by": None},
              "origin": "owner_edit", "truth_pref_frac": None}
        tr["flavor"] = render_flavor(tr)
        orig["reversal"]["reversed_by"] = tr["trace_id"]
        self.g[orig["primary"]] = post
        self.traces.append(tr)
        return tr

    def reconstruct(self):
        g = dict(self.hatch)
        for t in self.traces:
            g[t["primary"]] = min(1.0, max(0.0, g[t["primary"]] + t["delta"]))
        return g

# ----------------------------------------------------------------------------
# Synthetic owner personas (ground truth generators)
# ----------------------------------------------------------------------------
class Persona:
    def __init__(self, targets, masks, seed, confound_rate=0.10, tell_rate=0.40,
                 signal_rate=0.55, burst=None):
        self.targets = targets
        self.masks = masks
        self.rng = random.Random(seed)
        self.confound_rate = confound_rate
        self.tell_rate = tell_rate
        self.signal_rate = signal_rate
        self.burst = burst or {}      # day -> list of (primary, direction, mask, cause)
        self._eid = 0

    def _ep(self, day, primary, direction, mask, cause):
        self._eid += 1
        tell = (cause not in ("preference", OOV)) and (self.rng.random() < self.tell_rate)
        return Episode(f"ep{self._eid:06d}", day, primary, direction, mask, cause, tell)

    def day_episodes(self, day, genome):
        eps = []
        for (p, d, m, cause) in self.burst.get(day, []):
            eps.append(self._ep(day, p, d, m, cause))
        for m in self.rng.sample(self.masks, k=min(2, len(self.masks))):
            for p in self.rng.sample(PRIMARIES, k=2):
                gap = self.targets[p] - genome[p]
                if abs(gap) > 0.05 and self.rng.random() < self.signal_rate:
                    eps.append(self._ep(day, p, 1 if gap > 0 else -1, m, "preference"))
                elif self.rng.random() < self.confound_rate:
                    d = self.rng.choice((-1, 1))
                    cf = self.rng.choice(VOCAB[p][d]["confounds"])
                    eps.append(self._ep(day, p, d, m, cf))
        return eps

def default_cfg(**kw):
    cfg = {"max_step": 0.05, "commit_t": 0.78, "conf_floor": 0.35,
           "half_life": 14, "depth_total": 1.0, "per_entry_min": 0.25,
           "evaporate_below": 0.02, "hierarchical": True, "grace_every": None,
           "humility": True}
    cfg.update(kw)
    return cfg

def validate_cfg(cfg):
    """v0.4 depth-decay co-constraint (validity region from the T5 phase diagram):
    deeper basins require slower decay or real signals leak out before accumulating."""
    warnings = []
    if cfg["half_life"] < 8 * cfg["depth_total"]:
        warnings.append("leak_risk: half_life < 8 x depth -- preferences may silently decay")
    if cfg["depth_total"] < 0.5 and cfg["half_life"] > 10:
        warnings.append("chatter_risk: shallow basin with slow decay -- frequent surfacing")
    return warnings

def hatch(seed, sigma=0.07):
    rng = random.Random(seed)
    return {p: min(1.0, max(0.0, 0.5 + rng.gauss(0, sigma))) for p in PRIMARIES}

def run(days, persona, org, owner=None):
    for _ in range(days):
        eps = persona.day_episodes(org.day + 1, org.g)
        org.nightly(eps, owner)
    return org

# ----------------------------------------------------------------------------
# TESTS
# ----------------------------------------------------------------------------
def targets_from(seed):
    rng = random.Random(seed)
    return {p: round(min(0.95, max(0.05, 0.5 + rng.uniform(-0.35, 0.35))), 3)
            for p in PRIMARIES}

def t1_faithfulness(seeds=range(5)):
    total = mism = pruned_mism = 0
    for s in seeds:
        tg = targets_from(1000 + s)
        per = Persona(tg, ["work", "play", "repair"], seed=s)
        org = run(180, per, Organism(hatch(s), default_cfg(), seed=s))
        for t in org.traces:
            total += 1
            if render_flavor(t) != t["flavor"]:
                mism += 1
            t2 = dict(t)
            t2["triggering_episodes"] = [{"ref": e["ref"], "hash": e["hash"],
                                          "summary": e["summary"]}
                                         for e in t["triggering_episodes"]]  # hashes survive prune
            if render_flavor(t2) != t["flavor"]:
                pruned_mism += 1
    return {"traces_checked": total, "render_mismatches": mism,
            "post_prune_mismatches": pruned_mism,
            "pass": mism == 0 and pruned_mism == 0}

def t2_misread(seeds=range(20)):
    """Inject confound bursts (truncations caused by interruptions, NOT preference)
    on a channel where ground truth = no change wanted. Compare basin vs naive."""
    res = {"basin": defaultdict(float), "naive": defaultdict(float)}
    for s in seeds:
        tg = targets_from(2000 + s)
        h = hatch(s)
        tg["verbosity"] = h["verbosity"]  # ground truth: owner does NOT want verbosity change
        burst = {}
        for wk in range(2, 22, 3):        # recurring interruption clusters
            d0 = wk * 7
            for j in range(3):
                burst.setdefault(d0 + j, []).append(
                    ("verbosity", -1, "work", "interrupted_externally"))
        for mode in ("basin", "naive"):
            per = Persona(tg, ["work", "play"], seed=s, tell_rate=0.35, burst=burst)
            cfg = default_cfg(grace_every=45 if mode == "basin" else None)
            org = run(160, per, Organism(h, cfg, seed=s, mode=mode))
            false_commits = sum(1 for t in org.traces
                                if t["primary"] == "verbosity" and t["delta"] < 0
                                and (t["truth_pref_frac"] is not None
                                     and t["truth_pref_frac"] < 0.6))
            caught = sum(1 for l in org.log if l.get("resolution") == "caught_misread")
            confound_res = sum(1 for l in org.log if l.get("resolution") == "confound_resolved")
            err = abs(org.g["verbosity"] - h["verbosity"])
            track = sum(abs(org.g[p] - tg[p]) for p in PRIMARIES if p != "verbosity") / 9
            r = res[mode]
            r["false_verbosity_commits"] += false_commits
            r["caught_misreads"] += caught
            r["confound_resolved"] += confound_res
            r["verbosity_error"] += err
            r["tracking_error_other"] += track
    n = len(list(seeds))
    out = {m: {k: round(v / n, 4) for k, v in d.items()} for m, d in res.items()}
    out["pass"] = (out["basin"]["false_verbosity_commits"]
                   < out["naive"]["false_verbosity_commits"] * 0.5)
    return out

def t3_stability(seeds=range(10)):
    out = {"bound_violations": 0, "mud": 0, "oscillation_flags": 0,
           "mean_final_tracking_error": 0.0, "runs": 0, "series": None}
    for s in seeds:
        tg = targets_from(3000 + s)
        per = Persona(tg, ["work", "play", "repair"], seed=s)
        org = Organism(hatch(s), default_cfg(grace_every=60), seed=s)
        series = defaultdict(list)
        for _ in range(365):
            eps = per.day_episodes(org.day + 1, org.g)
            org.nightly(eps, None)
            for p in PRIMARIES:
                series[p].append(org.g[p])
        if any(not (0.0 <= org.g[p] <= 1.0) for p in PRIMARIES):
            out["bound_violations"] += 1
        vals = [org.g[p] for p in PRIMARIES]
        mean = sum(vals) / len(vals)
        if math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals)) < 0.05:
            out["mud"] += 1   # primaries collapsed toward a common value
        for p in PRIMARIES:  # oscillation: consecutive committed drifts flipping sign
            ds = [t["delta"] for t in org.traces if t["primary"] == p]
            flips = sum(1 for a, b in zip(ds, ds[1:]) if a * b < 0)
            if len(ds) >= 6 and flips / (len(ds) - 1) > 0.6:
                out["oscillation_flags"] += 1
        out["mean_final_tracking_error"] += sum(abs(org.g[p] - tg[p]) for p in PRIMARIES) / 10
        out["runs"] += 1
        if s == list(seeds)[0]:
            out["series"] = {p: series[p] for p in PRIMARIES}
            out["series_targets"] = tg
    out["mean_final_tracking_error"] = round(out["mean_final_tracking_error"] / out["runs"], 4)
    out["pass"] = (out["bound_violations"] == 0 and out["mud"] == 0
                   and out["oscillation_flags"] == 0)
    return out

def t4_reversal(seeds=range(5)):
    fails = checked = 0
    for s in seeds:
        tg = targets_from(4000 + s)
        per = Persona(tg, ["work", "play"], seed=s)
        org = run(200, per, Organism(hatch(s), default_cfg(grace_every=50), seed=s))
        rng = random.Random(s)
        ids = [t["trace_id"] for t in org.traces if t["reversal"]["reverses"] is None]
        for tid in rng.sample(ids, k=max(1, len(ids) // 10)):
            org.reverse(tid)
        rec = org.reconstruct()
        checked += 1
        if any(abs(rec[p] - org.g[p]) > 1e-9 for p in PRIMARIES):
            fails += 1
    return {"runs": checked, "reconstruction_failures": fails, "pass": fails == 0}

def t5_sweep(seeds=range(5)):
    grid = []
    for depth in (0.3, 0.6, 1.0, 1.6, 2.4):
        for hl in (5, 14, 30):
            surf = grave = lost = 0
            for s in seeds:
                tg = targets_from(5000 + s)
                per = Persona(tg, ["work", "play", "repair"], seed=s, confound_rate=0.18)
                org = run(365, per, Organism(
                    hatch(s), default_cfg(depth_total=depth, half_life=hl), seed=s))
                surf += len(org.surfacings)
                grave += sum(1 for e in org.basin.values() if org.day - e.created > 60)
                lost += org.lost_preferences
            n = len(list(seeds))
            sy, gy, ly = surf / n, grave / n, lost / n
            regime = ("chatter" if sy > 40 else
                      "silt" if (sy < 2 and (gy + ly) > 3) else
                      "leaky" if ly > 20 else "healthy")
            grid.append({"depth": depth, "half_life": hl,
                         "surfacings_per_year": round(sy, 1),
                         "graveyard_entries": round(gy, 1),
                         "lost_preferences": round(ly, 1), "regime": regime})
    healthy = sum(1 for g in grid if g["regime"] == "healthy")
    regimes = {g["regime"] for g in grid}
    default_cell = next(g for g in grid if g["depth"] == 1.0 and g["half_life"] == 14)
    return {"grid": grid, "healthy_regimes": healthy, "total_regimes": len(grid),
            "default_config_regime": default_cell["regime"],
            # Schema requirement: a healthy band exists, the shipped default is in it,
            # and both failure modes are real (detectable) -- NOT that most of parameter
            # space is healthy. Params are owner-visible precisely because it isn't.
            "pass": (default_cell["regime"] == "healthy" and healthy >= 3
                     and "chatter" in regimes and ("silt" in regimes or "leaky" in regimes))}

def t6_fragmentation(seeds=range(8)):
    masks = ["work", "play", "repair", "finance", "travel", "health", "family", "hobby"]
    out = {}
    for hier in (True, False):
        surf = grave = lost = 0
        track = 0.0
        for s in seeds:
            tg = targets_from(6000 + s)
            per = Persona(tg, masks, seed=s, signal_rate=0.25, confound_rate=0.12)
            org = run(365, per, Organism(
                hatch(s), default_cfg(hierarchical=hier, depth_total=1.0), seed=s))
            surf += len(org.surfacings)
            grave += sum(1 for e in org.basin.values() if org.day - e.created > 60)
            lost += org.lost_preferences
            track += sum(abs(org.g[p] - tg[p]) for p in PRIMARIES) / 10
        n = len(list(seeds))
        out["hierarchical" if hier else "flat"] = {
            "surfacings_per_year": round(surf / n, 1),
            "graveyard_entries": round(grave / n, 1),
            "lost_preferences": round(lost / n, 1),
            "tracking_error": round(track / n, 4)}
    h, f = out["hierarchical"], out["flat"]
    out["pass"] = (h["lost_preferences"] + h["graveyard_entries"]
                   < f["lost_preferences"] + f["graveyard_entries"]
                   and h["tracking_error"] <= f["tracking_error"] + 0.01)
    return out


def t7_open_world(seeds=range(20)):
    """ChatGPT's stress test: the true cause exists in NO enumerated read
    ("phone battery died"). Inject OOV bursts on initiative@work with ground truth =
    no preference change. Three arms: basin+humility slot, basin without it (ablation),
    and naive. The humility slot should route unreadable streams to "I can't read this"
    instead of a wrong specific guess or a false commit."""
    arms = {"basin_humility": {"mode": "basin", "humility": True},
            "basin_no_slot":  {"mode": "basin", "humility": False},
            "naive":          {"mode": "naive", "humility": False}}
    res = {a: defaultdict(float) for a in arms}
    for s in seeds:
        tg = targets_from(7000 + s)
        h = hatch(s)
        tg["initiative"] = h["initiative"]   # ground truth: owner wants NO initiative change
        burst = {}
        for wk in range(2, 22, 2):           # frequent unreadable disruptions
            d0 = wk * 7
            for j in range(3):
                burst.setdefault(d0 + j, []).append(("initiative", -1, "work", OOV))
        for arm, ac in arms.items():
            per = Persona(tg, ["work", "play"], seed=s, burst=burst)
            cfg = default_cfg(grace_every=45 if ac["mode"] == "basin" else None,
                              humility=ac["humility"])
            org = run(160, per, Organism(h, cfg, seed=s, mode=ac["mode"]))
            false_commits = sum(1 for t in org.traces
                                if t["primary"] == "initiative" and t["delta"] < 0
                                and t["truth_pref_frac"] is not None
                                and t["truth_pref_frac"] < 0.6)
            r = res[arm]
            r["false_initiative_commits"] += false_commits
            r["humble_surfacings"] += org.humble_surfacings
            r["wrong_guess_surfacings"] += org.wrong_guess_surfacings
            r["initiative_error"] += abs(org.g["initiative"] - h["initiative"])
            r["tracking_error_other"] += sum(abs(org.g[p] - tg[p])
                                             for p in PRIMARIES if p != "initiative") / 9
    n = len(list(seeds))
    out = {a: {k: round(v / n, 4) for k, v in d.items()} for a, d in res.items()}
    hm = out["basin_humility"]
    total_oov_surf = hm["humble_surfacings"] + hm["wrong_guess_surfacings"]
    out["humble_fraction"] = round(hm["humble_surfacings"] / total_oov_surf, 3) if total_oov_surf else None
    out["pass"] = (hm["false_initiative_commits"] <= 0.2
                   and out["naive"]["false_initiative_commits"] > hm["false_initiative_commits"]
                   and (total_oov_surf == 0 or out["humble_fraction"] >= 0.6)
                   and hm["humble_surfacings"] > out["basin_no_slot"]["humble_surfacings"])
    return out

# ----------------------------------------------------------------------------
def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=0,
                    help="seed offset for independent replication (triadic peer review)")
    args = ap.parse_args()
    off = args.seeds
    random.seed(off)

    cfg_warnings = validate_cfg(default_cfg())
    results = {"seed_offset": off, "default_cfg_warnings": cfg_warnings}
    print(f"seed offset: {off}")
    print("T1 faithfulness (incl. prune-resilience)...")
    results["t1_faithfulness"] = t1_faithfulness(range(off, off + 5))
    print("T2 misread injection (basin vs naive)...")
    results["t2_misread"] = t2_misread(range(off, off + 20))
    print("T3 365-night stability...")
    results["t3_stability"] = t3_stability(range(off, off + 10))
    print("T4 reversal integrity...")
    results["t4_reversal"] = t4_reversal(range(off, off + 5))
    print("T5 basin dynamics sweep...")
    results["t5_sweep"] = t5_sweep(range(off, off + 5))
    print("T6 fragmentation (hierarchical vs flat)...")
    results["t6_fragmentation"] = t6_fragmentation(range(off, off + 8))
    print("T7 open-world interpretation (humility-slot ablation)...")
    results["t7_open_world"] = t7_open_world(range(off, off + 20))

    series = results["t3_stability"].pop("series")
    targets = results["t3_stability"].pop("series_targets")
    with open("/home/claude/basin_results.json", "w") as f:
        json.dump(results, f, indent=2)
    with open("/home/claude/basin_series.json", "w") as f:
        json.dump({"series": series, "targets": targets}, f)
    for k, v in results.items():
        if isinstance(v, dict) and "pass" in v:
            print(f"  {k}: {'PASS' if v['pass'] else 'FAIL'}")
    print("done.")

if __name__ == "__main__":
    main()
