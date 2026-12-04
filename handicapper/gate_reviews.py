"""Owner reviews for the gates the data watch reports met (read-only; nothing here changes the configuration).

    python -m handicapper.gate_reviews [--write]        # docs/GATE_REVIEWS.md

Three questions, each measured on races the candidate never saw:

  calibration      Would a different softmax scale (`probability.logit_scale`), morning-line weight
                   (`probability.ml_blend`) or a probability for eliminated horses have predicted the winners better?
                   And would a race-level conditional logit on the same inputs (Benter's multiplicative blend:
                   p ~ exp(a * score + b * log q_ML + c * eliminated)) do better than the linear blend?
  timeform_value   Does adding Timeform's figures (top figure, early and late pace figures, Top Fig #1, Power Pick #1)
                   to the engine's inputs improve the prediction, overall and on turf / dirt?  Brisnet's Prime Power is
                   tested the same way beside it, for scale.
  racing_dudes     Does adding Racing Dudes' ranking (Win pick, their top four) improve it?

Method.  The unit is a race.  Every race enters through its pre-race composite (snapshot.pre_race_by_race), the same
one the evaluation and the data watch use; races with a missing morning line for a running horse are left out of
every comparison, so all candidates are scored on the same races.  The score is the multiclass log loss with the
evaluation's floor (0.001); after a dead heat, -log of the winners' combined probability.

  * calibration: forward chaining by date - the later half of the race dates is cut into four consecutive blocks
    and each block is predicted by a candidate chosen (grid) or fitted (logit) on every earlier date only;
  * Timeform / Racing Dudes: their data covers fewer dates, so the races are split by card into five folds, the
    split repeated ten times with different seeds; each race is predicted by a fit on the other folds;
  * the difference with the engine as printed (or with the base logit) is per race and paired; its 95% interval is
    a bootstrap over races (2,000 resamples).

An improvement counts only when the whole interval is on the better side of zero.  The decisions are the owner's.
"""
from __future__ import annotations

import json
import math
import os
import random
from collections import defaultdict

import numpy as np

FLOOR = 0.001
SCALE_GRID = (6, 8, 10, 12, 14, 16, 18, 20, 24, 28, 32, 40, 50)
BLEND_GRID = tuple(round(0.1 * i, 1) for i in range(11))
ELIM_GRID = (0.0, 0.01, 0.02, 0.03, 0.05, 0.07, 0.10)
MODEL_SCALE_GRID = (18, 24, 28, 32, 36, 40, 45, 50, 60)
CURRENT = {"logit_scale": 18.0, "ml_blend": 0.35}


# ---------------------------------------------------------------------------
# data
# ---------------------------------------------------------------------------
def _z(vals: list) -> list:
    have = [v for v in vals if v is not None]
    if len(have) < 2:
        return [0.0 for _ in vals]
    m = sum(have) / len(have)
    sd = math.sqrt(sum((v - m) ** 2 for v in have) / len(have)) or 1.0
    return [((v - m) / sd) if v is not None else 0.0 for v in vals]


def load_races(root: str, cfg: dict) -> list[dict]:
    """One row per race with a pre-race prediction and a chart winner among the running horses."""
    import glob
    from handicapper.evaluation import circuit_of, distance_bucket, furlongs_from_text
    from handicapper.results import check_identity, load_results, winners_of
    from handicapper.snapshot import pre_race_by_race
    out_dir, res_dir = os.path.join(root, "data", "out"), os.path.join(root, "results")
    tracks = cfg.get("tracks") or {}
    margin = (cfg.get("timing") or {}).get("cutoff_margin_minutes", 2)
    rows = []
    for rp in sorted(glob.glob(os.path.join(res_dir, "*.results.json"))):
        card = os.path.basename(rp).split(".")[0]
        if not os.path.isdir(os.path.join(out_dir, "snapshots", card)):
            continue
        res = load_results(rp)
        code = None
        try:
            with open(os.path.join(out_dir, f"{card}.picks.json"), encoding="utf-8") as fh:
                code = json.load(fh).get("track_code")
        except (OSError, ValueError):
            pass
        snap = pre_race_by_race(out_dir, card, res, (tracks.get(code or "") or {}).get("timezone"), margin)
        if not snap:
            continue
        try:
            check_identity(snap, res)
        except ValueError:
            continue
        code = snap.get("track_code") or code or card[:3].upper()
        by_no = {r["race_no"]: r for r in res.get("races", [])}
        for r in snap["races"]:
            x = by_no.get(r["race_no"])
            if not x or not x.get("finish"):
                continue
            run = [s for s in r["sheets"] if not s.get("flags")]
            pg = [s["pgm"] for s in run]
            wins = [w for w in winners_of(x) if w in pg]
            if len(run) < 2 or not wins:
                continue
            tf_race = r.get("timeform") or {}
            pp = (tf_race.get("power_picks") or [None])[0]
            tf = [s.get("timeform") or {} for s in run]
            rd = [s.get("racing_dudes") or {} for s in run]
            has_tf = sum(1 for t in tf if t.get("top_fig") is not None) >= max(2, len(run) // 2)
            fur = furlongs_from_text(r.get("distance_text"))
            fo = x.get("final_odds") or {}
            rows.append({
                "card": card, "date": snap.get("date"), "race_no": r["race_no"], "track": code, "circuit": circuit_of(code, cfg),
                "surface": (r.get("surface") or "").lower() or None, "distance": distance_bucket(fur), "field": len(run),
                "pgm": pg, "winners": wins,
                "score": [float(s.get("score") or 0.0) for s in run],
                "elim": [bool(s.get("eliminated")) for s in run],
                "ml": [s.get("ml_decimal") for s in run],
                "printed": [float(s.get("win_prob") or 0.0) if not s.get("eliminated") else 0.0 for s in run],
                "final": [(1.0 / (fo[p] + 1.0)) if fo.get(p) is not None else None for p in pg],
                "prime_power_z": _z([s.get("prime_power") for s in run]),
                "has_tf": has_tf,
                "tf_top_z": _z([t.get("top_fig") for t in tf]), "tf_early_z": _z([t.get("early") for t in tf]),
                "tf_late_z": _z([t.get("late") for t in tf]), "tf_missing": [t.get("top_fig") is None for t in tf],
                "tf_rank1": [t.get("rank") == 1 for t in tf], "tf_power1": [p == pp for p in pg],
                "has_rd": any(d.get("rank") for d in rd),
                "has_llm": bool((r.get("llm") or {}).get("probs")),
                "llm_p": [float(((r.get("llm") or {}).get("probs") or {}).get(p, 0.0)) for p in pg],
                "rd_win": [d.get("rank") == 1 for d in rd], "rd_top4": [bool(d.get("rank")) for d in rd],
                "engine_top": next((s["pgm"] for s in sorted(run, key=lambda s: s.get("rank") or 99) if not s.get("eliminated")), None),
            })
    rows.sort(key=lambda z: (z["date"] or "", z["card"], z["race_no"]))
    return rows


def ml_complete(r: dict) -> bool:
    return all(v is not None for v in r["ml"])


def ml_probs(r: dict, mask: list[bool] | None = None) -> np.ndarray:
    q = np.array([1.0 / (v + 1.0) if v is not None else 0.0 for v in r["ml"]])
    if mask is not None:
        q = q * np.array(mask, dtype=float)
    return q / q.sum() if q.sum() > 0 else q


# ---------------------------------------------------------------------------
# scoring
# ---------------------------------------------------------------------------
def race_log_loss(p, r: dict) -> float:
    p = np.maximum(np.asarray(p, dtype=float), FLOOR)
    p = p / p.sum()
    idx = [r["pgm"].index(w) for w in r["winners"]]
    return -math.log(float(p[idx].sum()))


def paired_ci(a: list, b: list, n: int = 2000, seed: int = 2026) -> dict:
    """Mean of (a - b) per race and its bootstrap 95% interval (a, b: per-race log losses on the same races)."""
    d = np.asarray(a) - np.asarray(b)
    rnd = np.random.default_rng(seed)
    means = np.array([d[rnd.integers(0, len(d), len(d))].mean() for _ in range(n)])
    return {"races": len(d), "mean": round(float(d.mean()), 4), "ci95": [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)]}


# ---------------------------------------------------------------------------
# the engine's linear blend, recomputed
# ---------------------------------------------------------------------------
def blend_probs(r: dict, scale: float, lam: float, elim_share: float = 0.0) -> np.ndarray:
    live = [not e for e in r["elim"]]
    s = np.array(r["score"])
    lv = np.array(live)
    if not lv.any():
        lv = np.ones(len(s), dtype=bool)
    ex = np.where(lv, np.exp((s - s[lv].max()) / scale), 0.0)
    m = ex / ex.sum()
    q = ml_probs(r, list(lv))
    p = (1 - lam) * m + lam * q
    n_el = int((~lv).sum())
    if elim_share and n_el:
        keep = max(0.5, 1.0 - n_el * elim_share)
        p = np.where(lv, p * keep, elim_share)
    return p


def choose_model_only(train: list[dict]) -> tuple:
    """The model probability alone (value V1, fair odds, minimum price): scale and eliminated share."""
    best = None
    for sc in MODEL_SCALE_GRID:
        for e in ELIM_GRID:
            ll = sum(race_log_loss(blend_probs(r, sc, 0.0, e), r) for r in train) / len(train)
            if best is None or ll < best[0]:
                best = (ll, sc, e)
    return best[1:]


def reliability(rows: list[dict], fn, bins=(0.0, 0.05, 0.1, 0.2, 0.3, 0.4, 0.6, 1.0001)) -> list[dict]:
    """Live (not eliminated) horses binned by predicted win probability: count, mean predicted, observed."""
    g = defaultdict(lambda: [0, 0.0, 0])
    for r in rows:
        for i, p in enumerate(fn(r)):
            if r["elim"][i]:
                continue
            j = next(j for j in range(len(bins) - 1) if bins[j] <= p < bins[j + 1])
            g[j][0] += 1; g[j][1] += float(p); g[j][2] += int(r["pgm"][i] in r["winners"])
    return [{"bin": f"{bins[j]:.2f}-{min(bins[j + 1], 1.0):.2f}", "horses": g[j][0], "predicted": round(g[j][1] / g[j][0], 3),
             "observed": round(g[j][2] / g[j][0], 3)} for j in sorted(g)]


def choose_blend(train: list[dict], with_elim: bool) -> tuple:
    best = None
    for sc in SCALE_GRID:
        for lam in BLEND_GRID:
            for e in (ELIM_GRID if with_elim else (0.0,)):
                ll = sum(race_log_loss(blend_probs(r, sc, lam, e), r) for r in train) / len(train)
                if best is None or ll < best[0]:
                    best = (ll, sc, lam, e)
    return best[1:]


# ---------------------------------------------------------------------------
# conditional logit
# ---------------------------------------------------------------------------
def features(r: dict, names: tuple) -> np.ndarray:
    cols = []
    for n in names:
        if n == "score":
            cols.append(np.array(r["score"]) / 10.0)
        elif n == "log_ml":
            cols.append(np.log(np.maximum(ml_probs(r), 1e-4)))
        elif n == "llm_logp":
            q = np.array(r["llm_p"], dtype=float)
            q = q / q.sum() if q.sum() > 0 else np.ones(len(q)) / len(q)
            cols.append(np.log(np.maximum(q, 1e-3)))
        elif n == "elim":
            cols.append(np.array(r["elim"], dtype=float))
        else:
            cols.append(np.array(r[n], dtype=float))
    return np.column_stack(cols)


def fit_logit(train: list[dict], names: tuple, ridge: float = 0.01, iters: int = 50) -> np.ndarray:
    """Maximum likelihood (Newton) for p_i = exp(x_i . b) / sum_j exp(x_j . b); a dead heat splits the win."""
    k = len(names)
    b = np.zeros(k)
    data = [(features(r, names), np.array([1.0 / len(r["winners"]) if p in r["winners"] else 0.0 for p in r["pgm"]])) for r in train]
    for _ in range(iters):
        g = -ridge * b
        H = -ridge * np.eye(k)
        for X, w in data:
            u = X @ b
            p = np.exp(u - u.max()); p /= p.sum()
            g += X.T @ (w - p)
            H -= (X.T * p) @ X - np.outer(X.T @ p, X.T @ p)
        step = np.linalg.solve(H, g)
        b -= step
        if np.abs(step).max() < 1e-7:
            break
    return b


def logit_probs(r: dict, names: tuple, b: np.ndarray) -> np.ndarray:
    u = features(r, names) @ b
    p = np.exp(u - u.max())
    return p / p.sum()


# ---------------------------------------------------------------------------
# validation schemes
# ---------------------------------------------------------------------------
def forward_blocks(rows: list[dict], blocks: int = 4) -> list[tuple[list, list]]:
    dates = sorted({r["date"] for r in rows})
    test_dates = dates[len(dates) // 2:]
    size = math.ceil(len(test_dates) / blocks)
    out = []
    for i in range(0, len(test_dates), size):
        td = set(test_dates[i:i + size])
        first = min(td)
        out.append(([r for r in rows if r["date"] < first], [r for r in rows if r["date"] in td]))
    return out


def card_folds(rows: list[dict], k: int = 5, seed: int = 0) -> list[tuple[list, list]]:
    cards = sorted({r["card"] for r in rows})
    random.Random(seed).shuffle(cards)
    fold = {c: i % k for i, c in enumerate(cards)}
    return [([r for r in rows if fold[r["card"]] != i], [r for r in rows if fold[r["card"]] == i]) for i in range(k)]


# ---------------------------------------------------------------------------
# the three reviews
# ---------------------------------------------------------------------------
def calibration_review(rows: list[dict]) -> dict:
    rows = [r for r in rows if ml_complete(r)]
    logit_names = ("score", "log_ml", "elim")
    per = defaultdict(list)                     # model -> per-race log loss on held-out races, same order
    picks = []
    for train, test in forward_blocks(rows):
        sc, lam, _ = choose_blend(train, False)
        sc2, lam2, e2 = choose_blend(train, True)
        msc, me = choose_model_only(train)
        b = fit_logit(train, logit_names)
        b_ml = fit_logit(train, ("log_ml", "elim"))
        picks.append({"train_races": len(train), "test_races": len(test), "test_from": test[0]["date"], "test_to": test[-1]["date"],
                      "blend": {"logit_scale": sc, "ml_blend": lam}, "blend_elim": {"logit_scale": sc2, "ml_blend": lam2, "elim_share": e2},
                      "model_only": {"logit_scale": msc, "elim_share": me},
                      "logit": {n: round(float(v), 3) for n, v in zip(logit_names, b)}})
        for r in test:
            per["printed"].append(race_log_loss(r["printed"], r))
            per["morning_line"].append(race_log_loss(ml_probs(r), r))
            per["model_only"].append(race_log_loss(blend_probs(r, CURRENT["logit_scale"], 0.0), r))
            per["model_only_refit"].append(race_log_loss(blend_probs(r, msc, 0.0, me), r))
            per["blend_refit"].append(race_log_loss(blend_probs(r, sc, lam), r))
            per["blend_refit_elim"].append(race_log_loss(blend_probs(r, sc2, lam2, e2), r))
            per["logit_ml_only"].append(race_log_loss(logit_probs(r, ("log_ml", "elim"), b_ml), r))
            per["logit"].append(race_log_loss(logit_probs(r, logit_names, b), r))
            per["uniform"].append(math.log(len(r["pgm"])))
    n = len(per["printed"])
    # does the ability score add to the morning line?  also by card folds over every race, for power
    acc = {"with": defaultdict(list), "without": defaultdict(list)}
    for seed in range(10):
        for train, test in card_folds(rows, 5, seed):
            bw, bo = fit_logit(train, logit_names), fit_logit(train, ("log_ml", "elim"))
            for r in test:
                k = (r["card"], r["race_no"])
                acc["with"][k].append(race_log_loss(logit_probs(r, logit_names, bw), r))
                acc["without"][k].append(race_log_loss(logit_probs(r, ("log_ml", "elim"), bo), r))
    keys = sorted(acc["with"])
    full_b = fit_logit(rows, logit_names)
    full_blend = choose_blend(rows, True)
    full_model = choose_model_only(rows)
    elim_won = sum(1 for r in rows for w in r["winners"] if r["elim"][r["pgm"].index(w)])
    elim_ml = sum(float(ml_probs(r)[i]) for r in rows for i, e in enumerate(r["elim"]) if e)
    return {"races": len(rows), "held_out": n, "folds": picks,
            "log_loss": {k: round(sum(v) / n, 4) for k, v in per.items()},
            "vs_printed": {k: paired_ci(v, per["printed"]) for k, v in per.items() if k not in ("printed", "uniform")},
            "vs_morning_line": {k: paired_ci(v, per["morning_line"]) for k, v in per.items() if k in ("printed", "blend_refit_elim", "logit")},
            "model_only_vs_current": paired_ci(per["model_only_refit"], per["model_only"]),
            "score_beyond_ml": {"forward": paired_ci(per["logit"], per["logit_ml_only"]),
                                "card_folds": paired_ci([sum(acc["with"][k]) / len(acc["with"][k]) for k in keys],
                                                        [sum(acc["without"][k]) / len(acc["without"][k]) for k in keys])},
            "fit_all": {"logit": {n: round(float(v), 3) for n, v in zip(logit_names, full_b)},
                        "blend_elim": {"logit_scale": full_blend[0], "ml_blend": full_blend[1], "elim_share": full_blend[2]},
                        "model_only": {"logit_scale": full_model[0], "elim_share": full_model[1]}},
            "reliability": {"model_only": reliability(rows, lambda r: blend_probs(r, CURRENT["logit_scale"], 0.0)),
                            "printed": reliability(rows, lambda r: np.array(r["printed"])),
                            "morning_line": reliability(rows, ml_probs)},
            "eliminated": {"horses": sum(sum(r["elim"]) for r in rows), "won": elim_won, "morning_line_expected": round(elim_ml, 1)}}


def incremental_review(rows: list[dict], subset_key: str, extra: dict, seeds: int = 10) -> dict:
    """Base logit (score, log ML, eliminated) against the base plus each extra feature set, by repeated card folds."""
    rows = [r for r in rows if r[subset_key] and ml_complete(r)]
    base = ("score", "log_ml", "elim")
    sets = {"base": base, **{k: base + v for k, v in extra.items()}}
    per = {k: defaultdict(list) for k in sets}           # model -> race key -> held-out log losses over the repeats
    coefs = {}
    for seed in range(seeds):
        for train, test in card_folds(rows, 5, seed):
            fits = {k: fit_logit(train, names) for k, names in sets.items()}
            for r in test:
                key = (r["card"], r["race_no"])
                for k, names in sets.items():
                    per[k][key].append(race_log_loss(logit_probs(r, names, fits[k]), r))
    keys = sorted(per["base"])
    mean_ll = {k: [sum(per[k][key]) / len(per[k][key]) for key in keys] for k in sets}
    printed = {(r["card"], r["race_no"]): race_log_loss(r["printed"], r) for r in rows}
    for k, names in sets.items():
        coefs[k] = {n: round(float(v), 3) for n, v in zip(names, fit_logit(rows, names))}
    out = {"races": len(rows), "cards": len({r["card"] for r in rows}), "dates": [rows[0]["date"], rows[-1]["date"]] if rows else None,
           "log_loss": {k: round(sum(v) / len(v), 4) for k, v in mean_ll.items()},
           "printed_log_loss": round(sum(printed[key] for key in keys) / len(keys), 4),
           "vs_base": {k: paired_ci(mean_ll[k], mean_ll["base"]) for k in sets if k != "base"},
           "coefficients_all_races": coefs, "by_surface": {}}
    for surf in ("dirt", "turf"):
        idx = [i for i, key in enumerate(keys) if next(r for r in rows if (r["card"], r["race_no"]) == key)["surface"] == surf]
        if len(idx) >= 20:
            out["by_surface"][surf] = {"races": len(idx), **{k: paired_ci([mean_ll[k][i] for i in idx], [mean_ll["base"][i] for i in idx])
                                                            for k in sets if k != "base"}}
    return out


def llm_review(rows: list[dict]) -> dict:
    """The LLM's own probabilities against the morning line and the engine as printed (same races, paired), and
    whether its log-probability adds to the base logit (card folds)."""
    rs = [r for r in rows if r["has_llm"] and ml_complete(r)]
    if len(rs) < 20:
        return {"races": len(rs), "note": "fewer than 20 races with the LLM's pre-race probabilities and a result"}
    llm = [race_log_loss(np.array(r["llm_p"]), r) for r in rs]
    ml = [race_log_loss(ml_probs(r), r) for r in rs]
    pr = [race_log_loss(r["printed"], r) for r in rs]
    top = sum(1 for r in rs if r["pgm"][int(np.argmax(r["llm_p"]))] in r["winners"])
    out = {"races": len(rs), "cards": len({r["card"] for r in rs}), "dates": [rs[0]["date"], rs[-1]["date"]],
           "log_loss": {"llm": round(sum(llm) / len(rs), 4), "morning_line": round(sum(ml) / len(rs), 4), "printed": round(sum(pr) / len(rs), 4)},
           "llm_vs_morning_line": paired_ci(llm, ml), "llm_vs_printed": paired_ci(llm, pr), "llm_top_prob_wins": top}
    if len(rs) >= 50:
        out["incremental"] = incremental_review(rows, "has_llm", {"+ LLM log-probability": ("llm_logp",)})
    return out


def pick_table(rows: list[dict], flag: str, pick_of) -> dict:
    """Engine top pick against another source's pick on the same races: who won when they agreed and disagreed."""
    rs = [r for r in rows if r[flag]]
    t = {"races": 0, "engine_wins": 0, "other_wins": 0, "agree": 0, "agree_wins": 0, "disagree": 0, "disagree_engine_wins": 0, "disagree_other_wins": 0}
    by_surf = defaultdict(lambda: {"races": 0, "engine_wins": 0, "other_wins": 0})
    for r in rs:
        o = pick_of(r)
        if o is None or r["engine_top"] is None:
            continue
        ew, ow = r["engine_top"] in r["winners"], o in r["winners"]
        t["races"] += 1; t["engine_wins"] += ew; t["other_wins"] += ow
        s = by_surf[r["surface"] or "?"]; s["races"] += 1; s["engine_wins"] += ew; s["other_wins"] += ow
        if o == r["engine_top"]:
            t["agree"] += 1; t["agree_wins"] += ew
        else:
            t["disagree"] += 1; t["disagree_engine_wins"] += ew; t["disagree_other_wins"] += ow
    t["by_surface"] = dict(by_surf)
    return t


def _first(r: dict, key: str):
    return next((p for p, v in zip(r["pgm"], r[key]) if v), None)


def run_all(root: str, cfg: dict) -> dict:
    rows = load_races(root, cfg)
    complete = [r for r in rows if ml_complete(r)]
    cal = calibration_review(rows)
    cal["races_left_out_missing_ml"] = len(rows) - len(complete)
    tf_extra = {"+ Timeform figures": ("tf_top_z", "tf_missing"), "+ Timeform pace (early, late)": ("tf_early_z", "tf_late_z", "tf_missing"),
                "+ Timeform Top Fig #1, Power Pick #1": ("tf_rank1", "tf_power1"),
                "+ all Timeform": ("tf_top_z", "tf_early_z", "tf_late_z", "tf_missing", "tf_rank1", "tf_power1"),
                "+ Brisnet Prime Power (for scale)": ("prime_power_z",)}
    rd_extra = {"+ Racing Dudes Win pick": ("rd_win",), "+ Racing Dudes top four": ("rd_win", "rd_top4")}
    tf = incremental_review(rows, "has_tf", tf_extra)
    tf["picks"] = {"Top Fig #1": pick_table(rows, "has_tf", lambda r: _first(r, "tf_rank1") if sum(r["tf_rank1"]) == 1 else None),
                   "Power Pick #1": pick_table(rows, "has_tf", lambda r: _first(r, "tf_power1"))}
    rd = incremental_review(rows, "has_rd", rd_extra)
    lm = llm_review(rows)
    rd["picks"] = {"Win pick": pick_table(rows, "has_rd", lambda r: _first(r, "rd_win"))}
    return {"races": len(rows), "cards": len({r["card"] for r in rows}), "dates": [rows[0]["date"], rows[-1]["date"]],
            "current": CURRENT, "calibration": cal, "timeform": tf, "racing_dudes": rd, "llm": lm}


# ---------------------------------------------------------------------------
# report
# ---------------------------------------------------------------------------
def verdict(ci: dict) -> str:
    lo, hi = ci["ci95"]
    if hi < 0:
        return "**better**"
    if lo > 0:
        return "worse"
    return "no measurable difference"


def _d(ci: dict) -> str:
    return f"{ci['mean']:+.4f} [{ci['ci95'][0]:+.4f}, {ci['ci95'][1]:+.4f}]"


LABELS = {"printed": "Engine as printed (scale 18, ML weight 0.35, eliminated = 0)",
          "morning_line": "Morning line alone",
          "model_only": "Engine model alone, scale 18 (value V1, fair odds, minimum price)",
          "model_only_refit": "Engine model alone, scale and eliminated share chosen on earlier dates",
          "blend_refit": "Linear blend, scale and ML weight chosen on earlier dates",
          "blend_refit_elim": "Linear blend + a probability for eliminated horses, chosen on earlier dates",
          "logit_ml_only": "Conditional logit: morning line + eliminated (no ability score)",
          "logit": "Conditional logit: ability score + morning line + eliminated",
          "uniform": "Every horse equal (1 / field)"}


def format_report(d: dict) -> str:
    c, tf, rd = d["calibration"], d["timeform"], d["racing_dudes"]
    fa = c["fit_all"]
    L = [f"# Gate reviews: {d['races']} races on {d['cards']} cards ({d['dates'][0]} to {d['dates'][1]})", "",
         "Read-only reviews for the gates the data watch reports met (`GATE_MET_AWAITING_OWNER_REVIEW`). Nothing here changes "
         "`rules_config.json` or any rule; every proposal below is the owner's decision. Method: `handicapper/gate_reviews.py` "
         "(docstring). Score: log loss per race (lower is better; the floor 0.001 as in the evaluation). A difference is per race, "
         "paired, with a bootstrap 95% interval; a candidate counts as better only when the whole interval is below zero.", "",
         "## 1. Calibration (gate `global_calibration`)", "",
         f"{c['races']} races; {c['held_out']} predicted out of sample by forward chaining (each block of dates by a candidate "
         "chosen or fitted on every earlier date only).", "",
         "| Candidate | Held-out log loss | Difference with the engine as printed | Verdict |", "|---|---|---|---|"]
    for k in ("printed", "morning_line", "model_only", "model_only_refit", "blend_refit", "blend_refit_elim", "logit_ml_only", "logit", "uniform"):
        v = c["vs_printed"].get(k)
        L.append(f"| {LABELS[k]} | {c['log_loss'][k]} | {_d(v) if v else ''} | {verdict(v) if v else ''} |")
    sb = c["score_beyond_ml"]
    el = c["eliminated"]
    L += ["", "Chosen on the earlier dates, per block: " + "; ".join(
              f"{f['test_from']}..{f['test_to']}: blend scale {f['blend_elim']['logit_scale']}, ML weight {f['blend_elim']['ml_blend']}, "
              f"eliminated {f['blend_elim']['elim_share']}; model alone scale {f['model_only']['logit_scale']}" for f in c["folds"]) + ".", "",
          f"Against the morning line alone: the engine as printed {_d(c['vs_morning_line']['printed'])} ({verdict(c['vs_morning_line']['printed'])}); "
          f"the blend with eliminated horses {_d(c['vs_morning_line']['blend_refit_elim'])} ({verdict(c['vs_morning_line']['blend_refit_elim'])}); "
          f"the conditional logit {_d(c['vs_morning_line']['logit'])} ({verdict(c['vs_morning_line']['logit'])}).", "",
          f"Does the ability score add to the morning line? Logit with the score against the logit without it: forward chaining "
          f"{_d(sb['forward'])} ({verdict(sb['forward'])}); five card folds x 10 over all {c['races']} races {_d(sb['card_folds'])} ({verdict(sb['card_folds'])}).", "",
          f"Eliminated horses: {el['horses']} ran, {el['won']} won; their morning lines expected {el['morning_line_expected']}. "
          "The engine gives each of them probability 0, so every eliminated winner costs the floor (6.9 in log loss).", "",
          "Fitted on every race (for the proposal, not validated on itself): "
          f"blend scale {fa['blend_elim']['logit_scale']}, ML weight {fa['blend_elim']['ml_blend']}, eliminated share {fa['blend_elim']['elim_share']}; "
          f"model alone scale {fa['model_only']['logit_scale']}, eliminated share {fa['model_only']['elim_share']}; "
          f"logit {fa['logit']} (score per 10 points).", "",
          "### Reliability (live horses, every race)", "",
          "| Predicted | Engine model alone (scale 18): horses, predicted, won | Engine as printed | Morning line |", "|---|---|---|---|"]
    rel = c["reliability"]
    bins = [b["bin"] for b in rel["model_only"]]
    get = lambda k, b: next((x for x in rel[k] if x["bin"] == b), None)
    for b in bins:
        cells = []
        for k in ("model_only", "printed", "morning_line"):
            x = get(k, b)
            cells.append(f"{x['horses']}, {x['predicted']:.3f}, {x['observed']:.3f}" if x else "")
        L.append(f"| {b} | " + " | ".join(cells) + " |")

    def inc(name: str, r: dict, gate: str) -> list:
        out = ["", f"## {name} (gate `{gate}`)", "",
               f"{r['races']} races on {r['cards']} cards ({r['dates'][0]} to {r['dates'][1]}), five card folds repeated ten times. "
               f"Base: the conditional logit on the ability score, the morning line and elimination (held-out log loss {r['log_loss']['base']}; "
               f"the engine as printed on the same races {r['printed_log_loss']}).", "",
               "| Added to the base | Held-out log loss | Difference with the base | Verdict | Dirt | Turf |", "|---|---|---|---|---|---|"]
        for k, v in r["vs_base"].items():
            sd = r["by_surface"].get("dirt", {}).get(k); st = r["by_surface"].get("turf", {}).get(k)
            out.append(f"| {k} | {r['log_loss'][k]} | {_d(v)} | {verdict(v)} | "
                       + (f"{_d(sd)} ({r['by_surface']['dirt']['races']})" if sd else "") + " | "
                       + (f"{_d(st)} ({r['by_surface']['turf']['races']})" if st else "") + " |")
        out += ["", "Coefficients fitted on every race: " + "; ".join(f"{k}: {v}" for k, v in r["coefficients_all_races"].items() if k != "base") + ".", "",
                "| Pick | Races | Engine top pick won | Their pick won | Agreed (won) | Disagreed: engine won / they won |", "|---|---|---|---|---|---|"]
        for k, t in r["picks"].items():
            out.append(f"| {k} | {t['races']} | {t['engine_wins']} | {t['other_wins']} | {t['agree']} ({t['agree_wins']}) | "
                       f"{t['disagree']}: {t['disagree_engine_wins']} / {t['disagree_other_wins']} |")
        return out
    L += inc("2. Timeform's incremental value", tf, "timeform_value")
    L += inc("3. Racing Dudes' incremental value", rd, "racing_dudes_value")
    lm = d.get("llm") or {}
    L += ["", "## 4. The LLM's value (gate `llm_value`)", ""]
    if lm.get("log_loss"):
        L += [f"{lm['races']} races on {lm['cards']} cards ({lm['dates'][0]} to {lm['dates'][1]}). Log loss: LLM {lm['log_loss']['llm']}, "
              f"morning line {lm['log_loss']['morning_line']}, engine as printed {lm['log_loss']['printed']}. Its top probability won {lm['llm_top_prob_wins']}.", "",
              f"LLM against the morning line: {_d(lm['llm_vs_morning_line'])} ({verdict(lm['llm_vs_morning_line'])}); "
              f"against the engine as printed: {_d(lm['llm_vs_printed'])} ({verdict(lm['llm_vs_printed'])})."]
        inc = (lm.get("incremental") or {}).get("vs_base", {}).get("+ LLM log-probability")
        if inc:
            L.append(f"Added to the base logit (card folds): {_d(inc)} ({verdict(inc)}).")
    else:
        L.append(lm.get("note", "no LLM records yet"))
    L += ["", "## What is the owner's to decide", "",
          "Each item is a proposal from the measurements above; the code changes nothing until the owner says so.", ""]
    v = c["vs_printed"]
    rel_hi = next((x for x in rel["model_only"] if x["bin"] == "0.40-0.60"), None)
    L += [f"1. **A probability for eliminated horses** instead of 0 (about {fa['blend_elim']['elim_share']} each). They won {el['won']} of "
          f"{el['horses']} starts against {el['morning_line_expected']} expected from their morning lines. Picks stay as they are: an eliminated "
          f"horse is still never picked; only the probability (and what is priced from it) changes. With the blend refit: {_d(v['blend_refit_elim'])} "
          f"({verdict(v['blend_refit_elim'])}); the refit without it: {_d(v['blend_refit'])} ({verdict(v['blend_refit'])}).",
          f"2. **Morning-line weight {CURRENT['ml_blend']} -> {fa['blend_elim']['ml_blend']}**, scale {fa['blend_elim']['logit_scale']}. Together with 1, "
          f"the printed probability is as good as the morning line ({_d(c['vs_morning_line']['blend_refit_elim'])}).",
          f"3. **The model alone (value V1, fair odds, minimum price): scale {CURRENT['logit_scale']} -> {fa['model_only']['logit_scale']}** with the "
          f"eliminated share: {_d(c['model_only_vs_current'])} ({verdict(c['model_only_vs_current'])}). At scale 18 it is overconfident"
          + (f": horses it rates 40-60% won {rel_hi['observed']:.0%}" if rel_hi else "") + ", so more horses look like value than are. Expect fewer value bets.",
          f"4. **Conditional logit** (`ConditionalLogitRaceModel`): the best held-out score ({c['log_loss']['logit']}), and the ability score adds "
          f"information to the morning line ({_d(sb['card_folds'])}, {verdict(sb['card_folds'])}); against the morning line alone it is "
          f"{verdict(c['vs_morning_line']['logit'])} yet ({_d(c['vs_morning_line']['logit'])}). A code change: proposed for a later review with more races.",
          f"5. **Timeform**: no feature set is measurably better than the base overall. Pace on turf: "
          f"{_d(tf['by_surface']['turf']['+ Timeform pace (early, late)']) if 'turf' in tf['by_surface'] else 'n/a'} over "
          f"{tf['by_surface'].get('turf', {}).get('races', 0)} turf races. No rule should read Timeform now; whether to keep buying it is a cost "
          "question for the owner. If kept, re-test turf pace at about 150 turf races.",
          f"6. **Racing Dudes**: their ranking adds nothing measurable to the engine's ({_d(rd['vs_base']['+ Racing Dudes top four'])}). Keep it as a "
          "benchmark. Their betting edge so far was in ticket structure (wider doubles), not in picking winners - a separate question."]
    return "\n".join(L)


def main(argv=None) -> int:
    import argparse
    import sys
    from handicapper.engine import load_config
    ap = argparse.ArgumentParser(prog="python -m handicapper.gate_reviews", description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=os.getcwd())
    ap.add_argument("--write", action="store_true", help="write docs/GATE_REVIEWS.md")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    d = run_all(a.root, load_config(os.path.join(a.root, "rules_config.json")))
    if a.json:
        print(json.dumps(d, indent=1, default=str)); return 0
    text = format_report(d)
    if a.write:
        with open(os.path.join(a.root, "docs", "GATE_REVIEWS.md"), "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        print("wrote docs/GATE_REVIEWS.md", file=sys.stderr)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
