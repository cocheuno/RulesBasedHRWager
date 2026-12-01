"""
One probability for the whole engine.

Every screen and ticket reads the same numbers, computed once per race over the horses that run (not an
also-eligible / main-track-only alternate):

  model_prob   softmax of the ability score over the live horses at `model_scale` points per e-fold: the engine's
               own opinion, used for fair odds, the value assessment (rule V1), the minimum win price and best bets;
  market_prob  the morning line renormalised over the live horses (1/(ML+1)); None when any live horse has no ML;
  win_prob     the blend  (1 - ml_blend) * softmax(score / logit_scale) + ml_blend * market  (Benter 1994: a model
               improves when it is combined with the public's line); the model alone when the market is unknown.

Eliminated horses keep `elim_share` each in model_prob and win_prob, and the live horses share the rest
(x max(0.5, 1 - n_eliminated * elim_share)).  An eliminated horse is still never picked or bet - the X rules stay
hard for selection - but it is not given a zero chance: on 519 races eliminated horses won 18 of 314 starts against
21.5 expected from their morning lines (docs/GATE_REVIEWS.md).

Settings (owner decisions 1-3 of 2026-12-01, measured on held-out races in docs/GATE_REVIEWS.md): logit_scale 18,
ml_blend 0.7 (was 0.35), model_scale 32 (model_prob was the scale-18 softmax), elim_share 0.05 (eliminated horses
had 0; `elim_floor` 0.02 applied only when pricing Pick 3 / Pick 4 tickets, which now read the same numbers).
"""
from __future__ import annotations

import math

DEFAULT_PROBABILITY = {
    "logit_scale": 18.0,   # points per e-fold of the softmax inside win_prob
    "ml_blend": 0.7,       # weight of the morning line in win_prob
    "model_scale": 32.0,   # points per e-fold of model_prob (fair odds, value V1, minimum price, best bets)
    "elim_share": 0.05,    # probability kept by each eliminated horse, in model_prob and win_prob
}


def validate(cfg: dict | None) -> dict:
    """The probability block with defaults filled in, or ValueError naming every setting outside its range:
    logit_scale and model_scale positive finite numbers, ml_blend in [0, 1], elim_share in [0, 0.25).  A blend above 1
    would print probabilities below zero and above one; this stops that at the config, not on the report.  The retired
    `elim_floor` is ignored."""
    cfg = dict(DEFAULT_PROBABILITY, **{k: v for k, v in (cfg or {}).items() if k != "elim_floor"})
    bad = []
    for key in ("logit_scale", "model_scale"):
        try:
            if not (0 < float(cfg[key]) < float("inf")):
                bad.append(f"{key} must be a positive finite number, not {cfg[key]!r}")
        except (TypeError, ValueError):
            bad.append(f"{key} must be a number, not {cfg[key]!r}")
    try:
        if not (0.0 <= float(cfg["ml_blend"]) <= 1.0):
            bad.append(f"ml_blend must be between 0 and 1, not {cfg['ml_blend']!r}")
    except (TypeError, ValueError):
        bad.append(f"ml_blend must be a number, not {cfg['ml_blend']!r}")
    try:
        if not (0.0 <= float(cfg["elim_share"]) < 0.25):
            bad.append(f"elim_share must be between 0 and 0.25, not {cfg['elim_share']!r}")
    except (TypeError, ValueError):
        bad.append(f"elim_share must be a number, not {cfg['elim_share']!r}")
    if bad:
        raise ValueError("probability settings: " + "; ".join(bad))
    return cfg


def softmax(scores: dict[str, float], scale: float) -> dict[str, float]:
    """p_i = exp(s_i / scale) / sum_j exp(s_j / scale)."""
    if not scores:
        return {}
    m = max(scores.values())
    ex = {k: math.exp((v - m) / scale) for k, v in scores.items()}
    z = sum(ex.values())
    return {k: v / z for k, v in ex.items()}


def market(mls: dict[str, float | None]) -> dict[str, float] | None:
    """Morning-line probabilities renormalised to 1 (takes the overround out); None when any price is missing."""
    if not mls or any(v is None for v in mls.values()):
        return None
    raw = {k: 1.0 / (v + 1.0) for k, v in mls.items()}
    z = sum(raw.values())
    return {k: v / z for k, v in raw.items()}


def fair_odds(p: float) -> float | None:
    return round((1 - p) / p, 1) if p > 0.001 else None


def race_probs(live: list[dict], cfg: dict | None = None, n_eliminated: int = 0) -> dict:
    """live: the sheets that can win (score, pgm, ml_decimal); n_eliminated: eliminated horses that run.
    Returns {model, market, win, blend, missing, keep, elim}: model and win for the live horses already carry the
    eliminated share (x keep); `elim` is the probability each eliminated horse keeps."""
    cfg = validate(cfg)
    scores = {s["pgm"]: s["score"] for s in live}
    keep = price_factor(n_eliminated, cfg) if scores else 1.0
    model = softmax(scores, cfg["model_scale"])
    inner = softmax(scores, cfg["logit_scale"])
    mkt = market({s["pgm"]: s.get("ml_decimal") for s in live})
    missing = [s["pgm"] for s in live if s.get("ml_decimal") is None]
    lam = cfg["ml_blend"] if mkt is not None else 0.0
    if mkt is not None:
        win = {k: (1 - lam) * inner[k] + lam * mkt[k] for k in scores}
    else:
        win = dict(model)                                  # no market: the engine's own opinion
    elim = round((1.0 - keep) / n_eliminated, 4) if n_eliminated and scores else 0.0   # = elim_share unless capped
    return {"model": {k: round(v * keep, 4) for k, v in model.items()}, "market": mkt and {k: round(v, 4) for k, v in mkt.items()},
            "win": {k: round(v * keep, 4) for k, v in win.items()}, "blend": lam, "missing": missing, "keep": round(keep, 4), "elim": elim}


def price_factor(n_eliminated: int, cfg: dict | None = None) -> float:
    """Share of the win probability left to the live horses when each eliminated horse keeps elim_share
    (never less than half)."""
    cfg = validate(cfg)
    return max(0.5, 1.0 - n_eliminated * cfg["elim_share"])
