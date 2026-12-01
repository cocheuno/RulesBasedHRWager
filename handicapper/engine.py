"""
Scoring engine + selection policy.

score(race) -> list of horse scoresheets (sorted best first), each with the
full audit trail of rule hits, plus the race-level selection (1-3 horses)
and a suggested bet structure.

Selection policy (all thresholds in rules_config.json -> "selection"):
  * hard eliminations (X rules with factor < 0) are removed from contention
    but still listed in the audit.
  * confidence = gap between the top score and the next contender,
    expressed in points.  A single is played when the gap >= single_gap
    and the top horse is not a hopeless underlay; two horses when the
    2nd is within pair_gap of the top; three otherwise (or when the race
    is contentious: 4+ horses within spread_gap of the leader).
  * races with fewer than min_field contenders are still scored but the
    report marks them "thin".
"""
from __future__ import annotations

import json
import math
import os
from collections import defaultdict

from . import rules as R
from . import multirace as MR
from . import research as RS
from .policy import apply_policy
from .plain import plain
from .probability import DEFAULT_PROBABILITY, fair_odds, race_probs, validate as validate_probability
from .timing import DEFAULT_TIMING
from .probability import DEFAULT_PROBABILITY, fair_odds, race_probs, validate as validate_probability
from .timing import DEFAULT_TIMING
from .wagering import DEFAULT_UNITS, DEFAULT_WAGERING, make_wager
from .research import DEFAULT_PRICING, DEFAULT_RESEARCH, o_min, validate_pricing, validate_research
from .policy import DEFAULT_POLICY
from .features import horse_features, race_context

DEFAULT_CONFIG = {
    "weights": {},                 # rule id -> weight override
    "disabled": [],                # rule ids switched off
    "selection": {
        "single_gap": 7.0,         # points clear of 2nd => 1-horse play
        "pair_gap": 4.0,           # 2nd within this of 1st => include
        "third_gap": 7.0,          # 3rd within this of 1st => include
        "spread_gap": 4.0,         # 4+ horses within this => contentious
        "max_picks": 3,
        "min_ml_for_win_bet": 1.5,  # <= 6/5 ML: no win bet, exotics only
        "win_margin": 0.15,        # a win bet also needs odds >= fair odds x (1 + margin): no bet at or under fair
        "min_field_trifecta": 5,   # tracks do not open a trifecta pool below this many starters ...
        "min_field_superfecta": 7, # ... nor a superfecta below this: no suggestion in a smaller field
        "value_overlay": 1.30,     # V1 overlay: ML >= fair x 1.30
        "value_underlay": 0.60,    # V1 underlay: ML <= fair x 0.60
    },
    "probability": dict(DEFAULT_PROBABILITY),  # the one win-probability model (see probability.py)
    "timing": dict(DEFAULT_TIMING),            # per-race cutoff margin (see timing.py)
    "multirace": dict(MR.DEFAULT_MULTIRACE),   # Pick 3 / Pick 4 construction (see multirace.py)
    "wagering": dict(DEFAULT_WAGERING),        # unit stake and what counts as a bet (see wagering.py)
    "pricing": dict(DEFAULT_PRICING),          # tau, costs, rebate: O_min = (1 + tau + costs - rebate) / p - 1 (see research.py)
    "research": dict(DEFAULT_RESEARCH),        # research probabilities and model status (see research.py)
    "wager_policy": dict(DEFAULT_POLICY),      # the owner's decisions table (see policy.py)
}


def _apply_layer(cfg: dict, layer: dict) -> None:
    """Overlay one config layer (the global file, or one track profile) onto cfg."""
    cfg["weights"].update(layer.get("weights", {}))
    if "disabled" in layer:
        cfg["disabled"] = list(layer["disabled"])
    cfg["selection"].update(layer.get("selection", {}))
    cfg["probability"].update(layer.get("probability", {}))
    cfg.setdefault("timing", dict(DEFAULT_TIMING)).update(layer.get("timing", {}))
    for k, v in layer.get("multirace", {}).items():
        if isinstance(v, dict) and isinstance(cfg["multirace"].get(k), dict):
            cfg["multirace"][k].update(v)
        else:
            cfg["multirace"][k] = v
    cfg["wagering"].update(layer.get("wagering", {}))
    cfg.setdefault("pricing", dict(DEFAULT_PRICING)).update(layer.get("pricing", {}))
    cfg.setdefault("research", dict(DEFAULT_RESEARCH)).update(layer.get("research", {}))
    cfg.setdefault("wager_policy", dict(DEFAULT_POLICY)).update(layer.get("wager_policy", {}))


def load_config(path: str | None, track_code: str | None = None) -> dict:
    """Global defaults <- rules_config.json <- rules_config.json["tracks"][track_code].

    Weights, thresholds and ticket parameters are track-specific priors; the profile is chosen from the
    track code the parser reads off the PP (card["track_code"]), or from --track-profile.  Unknown track:
    the global layer only, reported as profile "default"."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    cfg["tracks"], cfg["track_aliases"], cfg["circuits"] = {}, {}, {}
    if path and os.path.exists(path):
        user = json.load(open(path, encoding="utf-8"))
        _apply_layer(cfg, user)
        cfg["tracks"] = user.get("tracks", {})
        cfg["circuits"] = user.get("circuits", {})
        cfg["data_watch"] = user.get("data_watch", {})       # thresholds and gate wording are the owner's (evaluation.py)
        cfg["track_aliases"] = user.get("track_aliases", {})
    cfg["track_profile"] = "default"
    code = (track_code or "").upper()
    if code and code in cfg["tracks"]:
        _apply_layer(cfg, cfg["tracks"][code])
        cfg["track_profile"] = code
    elif code:
        cfg["track_profile"] = f"default (no profile for {code})"
    validate_config(cfg)
    return cfg


def validate_config(cfg: dict) -> None:
    """Reject settings that would make the engine print nonsense: probability ranges, non-finite weights, negative
    selection gaps, and rule ids in weights/disabled that no rule carries.  Raises ValueError naming each one."""
    bad = []
    try:
        validate_probability(cfg.get("probability"))
    except ValueError as e:
        bad.append(str(e))
    known = {rl.id for rl in R.RULES} | {rl.id for rl in MR.HRULES}
    for rid, w in cfg.get("weights", {}).items():
        if rid not in known:
            bad.append(f"weights: unknown rule id {rid!r}")
        elif not isinstance(w, (int, float)) or w != w or abs(w) == float("inf"):
            bad.append(f"weights[{rid}] must be a finite number, not {w!r}")
    for rid in cfg.get("disabled", []):
        if rid not in known:
            bad.append(f"disabled: unknown rule id {rid!r}")
    for fn, key in ((validate_pricing, "pricing"), (validate_research, "research")):
        try:
            fn(cfg.get(key))
        except ValueError as e:
            bad.append(str(e))
    sel = cfg.get("selection", {})
    for k in ("single_gap", "pair_gap", "third_gap", "spread_gap", "min_ml_for_win_bet", "win_margin"):
        v = sel.get(k)
        if v is not None and (not isinstance(v, (int, float)) or v < 0):
            bad.append(f"selection.{k} must be a number >= 0, not {v!r}")
    if sel.get("max_picks") is not None and not (isinstance(sel["max_picks"], int) and 1 <= sel["max_picks"] <= 4):
        bad.append(f"selection.max_picks must be 1..4, not {sel['max_picks']!r}")
    mm = (cfg.get("timing") or {}).get("cutoff_margin_minutes", 2)
    if not isinstance(mm, (int, float)) or not (0 <= mm <= 60):
        bad.append(f"timing.cutoff_margin_minutes must be 0..60, not {mm!r}")
    for code, prof in (cfg.get("tracks") or {}).items():
        tz = prof.get("timezone")
        if tz:
            try:
                from zoneinfo import ZoneInfo; ZoneInfo(tz)
            except Exception:
                bad.append(f"tracks.{code}.timezone {tz!r} is not an IANA zone")
    if bad:
        raise ValueError("rules_config: " + "; ".join(bad))


def resolve_track_code(card: dict, cfg: dict) -> str | None:
    """The card's track code (parser), else the track name mapped through rules_config.json["track_aliases"]."""
    code = card.get("track_code")
    if code:
        return code.upper()
    name = (card.get("track") or "").strip().lower()
    for alias, c in cfg.get("track_aliases", {}).items():
        if alias.lower() == name:
            return c.upper()
    return None


def score_race(race: dict, cfg: dict) -> dict:
    feats = {h["pgm"]: horse_features(h, race) for h in race["horses"]}
    ctx = race_context(race, feats)                       # active field only (no AE / MTO)
    active = {k: v for k, v in feats.items() if k not in ctx["alternates"]}
    cond_ctx = {alt: race_context(race, dict(active, **{alt: feats[alt]})) for alt in ctx["alternates"]}
    sel = dict(cfg["selection"], pricing=cfg.get("pricing"))
    sheets = []
    for h in race["horses"]:
        f = feats[h["pgm"]]
        ctx_h = cond_ctx.get(h["pgm"], ctx)              # an alternate is judged as if it had drawn in
        hits, total, eliminated, flags = [], 0.0, False, []
        for rl in R.RULES:
            if rl.id in cfg["disabled"]:
                continue
            w = cfg["weights"].get(rl.id, rl.weight)
            try:
                res = rl.fn(f, ctx_h)
            except Exception as e:  # a rule bug must never kill the run; record it
                hits.append({"rule": rl.id, "name": rl.name, "points": 0.0, "note": f"RULE ERROR {e!r}"})
                continue
            if res is None:
                continue
            factor, note = res
            if factor is None:
                continue
            if rl.hard:
                if factor < 0:
                    eliminated = True
                    hits.append({"rule": rl.id, "name": rl.name, "points": 0.0, "note": plain("ELIMINATED: " + note)})
                else:
                    flags.append(plain(note))
                    hits.append({"rule": rl.id, "name": rl.name, "points": 0.0, "note": plain("FLAG: " + note)})
                continue
            pts = round(factor * w, 2)
            if pts == 0:
                continue
            total += pts
            hits.append({"rule": rl.id, "name": rl.name, "points": pts, "note": plain(note)})
        sheets.append({
            "pgm": h["pgm"], "name": h["name"], "ml_odds": h["ml_odds"], "ml_decimal": h["ml_decimal"],
            "run_style": h["run_style"], "speed_pts": h["speed_pts"], "prime_power": h["prime_power"],
            "score": round(total, 2), "eliminated": eliminated, "flags": flags, "hits": hits,
            "sheet": f.get("sheet"), "timeform": f.get("timeform"), "racing_dudes": f.get("racing_dudes"), "missing": f.get("missing") or [],
            "features": {k: v for k, v in f.items() if not k.startswith("_") and k not in ("last", "positives", "negatives", "trainer_angles", "trainer_flagged", "sheet", "timeform", "racing_dudes", "missing")},
        })
    # ---- measured angles (no points): past-race track condition and Brisnet's race-type statistics
    from .angles import race_angles, today_condition
    tc, tc_basis = today_condition(race)
    am = race_angles(race, sheets, tc)
    for s in sheets:
        s["angles"] = am.get(s["pgm"], [])
    # ---- probabilities: one model for the race over the horses that run (not AE/MTO); live horses share what the
    # eliminated ones keep (elim_share each) - an eliminated horse is never picked, but its chance is not zero
    live = [s for s in sheets if not s["eliminated"] and not s["flags"]]
    n_elim = sum(1 for s in sheets if s["eliminated"] and not s["flags"])
    pr = race_probs(live, cfg.get("probability"), n_elim)
    for s in sheets:
        elim_p = pr["elim"] if (s["eliminated"] and not s["flags"]) else 0.0
        s["model_prob"] = pr["model"].get(s["pgm"], elim_p)
        s["market_prob"] = (pr["market"] or {}).get(s["pgm"])
        s["win_prob"] = pr["win"].get(s["pgm"], elim_p)
        s["implied_prob"] = s["model_prob"]                 # older name, kept for readers of picks.json
        s["fair_odds"] = fair_odds(s["model_prob"]) if s["pgm"] in pr["model"] else None
        s["value"] = None
    # ---- value (V1): the engine's fair odds against the morning line.  Reported beside the score, never in it:
    # the ability rank must not move because the price is generous or short.
    w_v1 = cfg["weights"].get("V1", next(r.weight for r in R.RULES if r.id == "V1"))
    for s in live:
        if s["ml_decimal"] is None or s["fair_odds"] is None or "V1" in cfg["disabled"]:
            continue
        ml, fair = s["ml_decimal"], s["fair_odds"]
        edge = round(ml / fair - 1.0, 2) if fair else None
        if ml >= fair * sel["value_overlay"] and ml > 1.2:
            pts, label = round(1.0 * w_v1, 2), "overlay"
        elif ml <= fair * sel["value_underlay"]:
            pts, label = round(-0.8 * w_v1, 2), "underlay"
        else:
            s["value"] = {"label": "fair", "points": 0.0, "edge": edge}
            continue
        s["value"] = {"label": label, "points": pts, "edge": edge}
        s["hits"].append({"rule": "V1", "name": "Morning-line value", "points": pts, "value": True,
                          "note": plain(f"{label}: ML {s['ml_odds']} vs fair {fair}-1 (value, not in the ability score)")})
    # ranks are among the horses that run; an alternate gets the rank it *would* hold if it drew in
    sheets.sort(key=lambda s: (bool(s["flags"]), s["eliminated"], -s["score"]))
    running = [s for s in sheets if not s["flags"]]
    for i, s in enumerate(running, 1):
        s["rank"] = i
        s["conditional_rank"] = None
    for s in sheets:
        if s["flags"]:
            s["rank"] = None
            s["conditional_rank"] = 1 + sum(1 for x in running if x["eliminated"] < s["eliminated"] or
                                            (x["eliminated"] == s["eliminated"] and x["score"] > s["score"]))
        s["min_win_odds"] = None if (s["eliminated"] or s["flags"]) else win_price(s, sel)["min_odds"]
    picks, structure, confidence, note = select(sheets, sel)
    return {
        "race_no": race["race_no"], "class_text": race.get("class_text"), "distance_text": race.get("distance_text"),
        "post_time": race.get("post_time"),
        "surface": race.get("surface"), "field_size": ctx["n"], "alternates": ctx["alternates"], "pars": race.get("pars"),
        "pace_shape": ctx["pace_shape"], "lone_speed": ctx["lone_speed"], "num_early": ctx["num_early"],
        "inputs": race.get("inputs"), "surface_switch": race.get("surface_switch"), "track_condition_morning": race.get("track_condition_morning"),
        "picks": picks, "bet_structure": structure, "confidence": confidence, "selection_note": note,
        "brisnet": race.get("brisnet"), "wagers_menu": race.get("wagers"), "sheets": sheets,
    }


def win_price(s: dict, sel: dict) -> dict:
    """Minimum acceptable odds for a win bet on this horse, and whether the morning line meets it.
    min_odds = max(min_ml_for_win_bet, O_min) with O_min = (1 + tau + costs - rebate) / p - 1 (research.py; the
    old fair x 1.15 is replaced; break-even odds 1/p - 1 are reported beside it).  ok is True (bet), False (price too short)
    or None when the PPs carry no morning line: then the price is unknown, the bet is advisory ("take X-1 or
    better on the board") and is never counted as a bet placed.  A missing price is never treated as a long one."""
    floor = float(sel["min_ml_for_win_bet"])
    pricing = validate_pricing(sel.get("pricing"))
    fair = s.get("fair_odds")                                   # break-even odds 1/p - 1
    p = s.get("model_prob") if s.get("model_prob") else (1.0 / (fair + 1.0) if fair is not None else None)
    need = o_min(p, pricing) if p else None                     # (1 + tau + costs - rebate) / p - 1
    min_odds = floor if need is None else max(floor, need)
    ml = s.get("ml_decimal")
    out = {"min_odds": min_odds, "ml": ml, "fair": fair, "break_even": fair, "o_min": need, "tau": pricing["tau"]}
    if ml is None:
        return out | {"ok": None, "why": f"no morning line in the PPs; take {min_odds:g}-1 or better on the board"}
    if ml < floor:
        return out | {"ok": False, "why": f"ML {s.get('ml_odds')} is below {floor:g}-1"}
    if ml < min_odds:
        return out | {"ok": False, "why": f"ML {s.get('ml_odds')} is under the {min_odds:g}-1 needed for a {pricing['tau']:.0%} return (break-even {fair}-1)"}
    return out | {"ok": True, "why": f"ML {s.get('ml_odds')}, take {min_odds:g}-1 or better"}


def select(sheets: list[dict], sel: dict):
    # also-eligible / MTO horses cannot be relied on to run: they are reported as conditional alternates
    ae = [s for s in sheets if not s["eliminated"] and s["flags"]]
    live = [s for s in sheets if not s["eliminated"] and not s["flags"]]
    if not live:
        return [], "PASS", "none", "no contenders survive the eliminations"
    picks, structure, confidence, note = _select_live(live, sel)
    for s in ae:
        if (s.get("conditional_rank") or 99) <= 3:
            note += (f"; #{s['pgm']} {s['name']} ({s['flags'][0].split(' - ')[0]}) would rank {s['conditional_rank']} "
                     f"if it draws in. It is in no bet until it does")
    return picks, structure, confidence, note


def _select_live(live: list[dict], sel: dict):
    top = live[0]
    gap2 = (top["score"] - live[1]["score"]) if len(live) > 1 else 99.0
    gap3 = (top["score"] - live[2]["score"]) if len(live) > 2 else 99.0
    within_spread = sum(1 for s in live if top["score"] - s["score"] <= sel["spread_gap"])
    contentious = within_spread >= 4
    picks = [top["pgm"]]
    if gap2 >= sel["single_gap"] and not contentious:
        confidence = "high"
        note = f"#{top['pgm']} is {gap2:.1f} points clear"
    else:
        if gap2 <= sel["pair_gap"] or contentious:
            picks.append(live[1]["pgm"])
        elif len(live) > 1 and gap2 < sel["single_gap"]:
            picks.append(live[1]["pgm"])
        if len(live) > 2 and (gap3 <= sel["third_gap"]) and len(picks) < sel["max_picks"]:
            picks.append(live[2]["pgm"])
        confidence = "low" if contentious else "medium"
        note = f"gap to 2nd {gap2:.1f}, to 3rd {gap3:.1f}" + (", contentious" if contentious else "")
    picks = picks[: sel["max_picks"]]
    # bet structure: a win bet only at an acceptable price; no morning line = price unknown, advisory only
    wp = win_price(top, sel)
    if wp["ok"] is True:
        win = f"WIN (take {wp['min_odds']:g}-1 or better)"
    elif wp["ok"] is None:
        win = f"WIN only if the board shows {wp['min_odds']:g}-1 or better (no morning line in the PPs)"
    else:
        win = None
    if len(picks) == 1:
        structure = win if win else f"KEY in exactas/trifectas, no win bet ({wp['why']})"
    elif len(picks) == 2:
        a, b = picks
        structure = f"EXACTA box {a}-{b}; WIN on the longer-priced of the two at 5/2 or better"
    else:
        structure = f"TRIFECTA box {'-'.join(picks)}; EXACTA box top two; " + (win.replace("WIN", f"WIN on #{picks[0]}", 1) if win else f"no win bet on #{picks[0]} ({wp['why']})")
    return picks, structure, confidence, note


def score_card(card: dict, cfg: dict, multirace: bool = True) -> dict:
    out = {"source": card.get("source"), "track": card.get("track"), "track_code": card.get("track_code"),
           "date": card.get("date"), "track_profile": cfg.get("track_profile", "default"), "races": []}
    for race in card["races"]:
        out["races"].append(score_race(race, cfg))
    mr_cfg = dict(cfg["multirace"], probability=cfg.get("probability", DEFAULT_PROBABILITY))
    for r in out["races"]:
        r["leg"] = MR.leg_summary(r, mr_cfg) if multirace else None
    sel = dict(cfg["selection"], pricing=cfg.get("pricing"))
    for i, r in enumerate(out["races"]):
        nxt = out["races"][i + 1] if i + 1 < len(out["races"]) else None
        r["wagers"] = primary_wagers(r, sel)
        r["other_wagers"] = other_wagers(r, nxt, sel, r["wagers"], units=cfg.get("wagering", {}).get("units"))
        ps_w, ps_t = RS.place_show_wagers(r, cfg.get("pricing"), cfg.get("wagering", {}).get("units"))   # Phase D: place and show candidates
        r["wagers"].extend(ps_w); r["other_wagers"].extend(ps_t)
        mins = {s["pgm"]: s.get("min_win_odds") for s in r["sheets"]}
        for w in r["wagers"]:
            if w["type"] == "WIN":        # the price each horse must show at post time; the evaluation checks it
                w["min_odds_by"] = {k: mins.get(k) for k in w["legs"][0]}
                w.setdefault("min_odds", w["min_odds_by"].get(w["legs"][0][0]))
    apply_policy(out, cfg)                      # the owner's decisions table: suppress, record, never silently
    for r in out["races"]:                      # Phase F: everything said about a horse in plain English
        r["bet_structure"] = plain(r.get("bet_structure"))
        r["selection_note"] = plain(r.get("selection_note"))
        r["other_wagers"] = [plain(t) for t in r.get("other_wagers", [])]
        for w in r.get("wagers", []):
            w["label"] = plain(w.get("label"))
        if r.get("policy"):
            r["policy"]["notes"] = [plain(t) for t in r["policy"].get("notes", [])]
    out["multirace"] = MR.build_all(out, mr_cfg) if multirace else None
    return out


def primary_wagers(r: dict, sel: dict) -> list[dict]:
    """The primary play as wager structures (mirrors the bet_structure text from select())."""
    p = r["picks"]
    if not p:
        return []
    names = {s["pgm"]: s for s in r["sheets"]}
    wp = win_price(names[p[0]], sel)
    n = r["race_no"]
    W = []

    def win(k, extra=""):
        w = win_price(names[k], sel)
        return make_wager("WIN", [[k]], False, f"WIN #{k}{extra} (take {w['min_odds']:g}-1 or better)", "primary", n) | {"min_odds": w["min_odds"]}

    if len(p) == 1:
        if wp["ok"] is True:
            W.append(win(p[0]))
    elif len(p) == 2:
        W.append(make_wager("EXACTA", [p, p], True, f"EXACTA box #{p[0]}-#{p[1]}", "primary", n))
        priced = [k for k in p if names[k]["ml_decimal"] is not None]
        if len(priced) == 2:                      # the longer-priced of the pair, only when both are priced
            longer = max(priced, key=lambda k: names[k]["ml_decimal"])
            if names[longer]["ml_decimal"] >= 2.5 and win_price(names[longer], sel)["ok"] is True:
                W.append(win(longer, " (longer-priced of the pair)"))
    else:
        if r["field_size"] >= sel.get("min_field_trifecta", 5):
            W.append(make_wager("TRIFECTA", [p, p, p], True, "TRIFECTA box " + "-".join("#" + k for k in p), "primary", n))
        W.append(make_wager("EXACTA", [p[:2], p[:2]], True, f"EXACTA box #{p[0]}-#{p[1]}", "primary", n))
        if wp["ok"] is True:
            W.append(win(p[0]))
    return W


def other_wagers(r: dict, nxt: dict | None, sel: dict, structs: list | None = None, units: dict | None = None) -> list[str]:
    """Exotic / secondary wagers for one race, built from the ranked live horses, the race confidence and the
    leg grading (A/B, vulnerable favourite) when it is available.  Deterministic; every line names the horses.

    Policy (Crist *Exotic Betting*, Meadow, Davidowitz):
      * high confidence: key the top horse on top of exactas; in trifectas key it first OR second over the next
        three (a standout that runs second still pays the ticket); no WIN bet under 3/2 ML, use it as a horizontal
        single instead; a superfecta key only in 8+ horse fields.
      * medium: exacta box of the top two and a part-wheel over the third; trifecta BOX of the top four (the
        opinion is "one of these", not "this one on top"); WIN only on a horse V1 marked as an overlay.
      * low / contentious: no win bet unless an overlay; trifecta box of the top four (three when only three are
        live); treat the race as a spread leg in the Pick 3 / 4.
      Structure note (11/07 review): on 41 races the engine's top four filled the whole trifecta nine times and
      the keyed part-wheels cashed none of them; a four-horse box at $0.50 ($12) would have cashed all nine.
      * vulnerable favourite (H5): structure exactas with the favourite underneath only.
      * daily double: this race's A horses with the next race's A horses (cost at the configured double unit).
    """
    live = [x for x in r["sheets"] if not x["eliminated"] and not x["flags"]]
    if len(live) < 2:
        return ["PASS: fewer than two live contenders"]
    p = [x["pgm"] for x in live[:5]]
    a, b, c = p[0], p[1], (p[2] if len(p) > 2 else None)
    d = p[3] if len(p) > 3 else None
    e = p[4] if len(p) > 4 else None
    top = live[0]
    wp = win_price(top, sel)
    conf = r["confidence"]
    tri_ok = r["field_size"] >= sel.get("min_field_trifecta", 5)       # no pool below the track minimum
    super_ok = r["field_size"] >= sel.get("min_field_superfecta", 7)
    leg = r.get("leg") or {}
    fav = leg.get("favorite")
    overlays = [x for x in live[:3] if any(h["rule"] == "V1" and h["points"] > 0 for h in x["hits"])]
    W: list[str] = []

    def hs(*ks):
        return ",".join(f"#{k}" for k in ks if k)

    def add(wtype, legs, box=False, races=None):
        """record the structured form of the line just appended to W (skipped when W holds advice only)"""
        if structs is not None:
            structs.append(make_wager(wtype, [[k for k in leg if k] for leg in legs], box, W[-1], "other",
                                      r["race_no"], races))

    if conf == "high":
        W.append(f"EXACTA key {hs(a)} over {hs(b, c, d)}")
        add("EXACTA", [[a], [b, c, d]])
        if c and tri_ok:
            W.append(f"TRIFECTA key {hs(a)} / {hs(b, c, d)} / {hs(b, c, d, e)}")
            add("TRIFECTA", [[a], [b, c, d], [b, c, d, e]])
            W.append(f"TRIFECTA key second {hs(b, c, d)} / {hs(a)} / {hs(b, c, d, e)} (a standout that runs second still pays)")
            add("TRIFECTA", [[b, c, d], [a], [b, c, d, e]])
        elif c:
            W.append(f"no trifecta: {r['field_size']} starters, under the {sel.get('min_field_trifecta', 5)}-horse pool minimum")
        if wp["ok"] is True:
            W.append(f"WIN {hs(a)} ({wp['why']}; fair {top['fair_odds']}-1)")
            add("WIN", [[a]])
            structs[-1]["min_odds"] = wp["min_odds"]
        elif wp["ok"] is None:
            W.append(f"WIN {hs(a)} only if the board shows {wp['min_odds']:g}-1 or better (no morning line in the PPs; fair {top['fair_odds']}-1) - not counted as a bet")
        else:
            W.append(f"no WIN bet on {hs(a)} ({wp['why']}): use it as a single in the Pick 3 / Pick 4 instead")
        if super_ok and r["field_size"] >= 8 and e:
            W.append(f"SUPERFECTA key {hs(a)} / {hs(b, c, d)} / {hs(b, c, d)} / {hs(b, c, d, e)}")
            add("SUPERFECTA", [[a], [b, c, d], [b, c, d], [b, c, d, e]])
    elif conf == "medium":
        W.append(f"EXACTA box {hs(a, b)}" + (f"; EXACTA part-wheel {hs(a, b)} / {hs(a, b, c)}" if c else ""))
        add("EXACTA", [[a, b], [a, b, c]] if c else [[a, b], [a, b]])
        if c and tri_ok:
            box = [k for k in (a, b, c, d) if k]
            W.append(f"TRIFECTA box {'-'.join('#' + k for k in box)}")
            add("TRIFECTA", [box, box, box], box=True)
        elif c:
            W.append(f"no trifecta: {r['field_size']} starters, under the {sel.get('min_field_trifecta', 5)}-horse pool minimum")
        if overlays:
            W.append("WIN on the overlay: " + "; ".join(f"{hs(x['pgm'])} (ML {x['ml_odds']} vs fair {x['fair_odds']}-1; take {win_price(x, sel)['min_odds']:g}-1 or better)" for x in overlays))
            add("WIN", [[x["pgm"] for x in overlays]])
        else:
            W.append("no WIN bet: neither of the top two is an overlay at the morning line")
    else:
        box = [k for k in (a, b, c, d) if k]
        if tri_ok and len(box) >= 3:
            W.append(f"TRIFECTA box {'-'.join('#' + k for k in box)} (contentious: spread, do not key)")
            add("TRIFECTA", [box, box, box], box=True)
        elif len(box) >= 3:
            W.append(f"no trifecta: {r['field_size']} starters, under the {sel.get('min_field_trifecta', 5)}-horse pool minimum")
        W.append(f"EXACTA box {'-'.join('#' + k for k in box[:3])}")
        add("EXACTA", [box[:3], box[:3]], box=True)
        if overlays:
            W.append("WIN on the overlay: " + "; ".join(f"{hs(x['pgm'])} (ML {x['ml_odds']} vs fair {x['fair_odds']}-1; take {win_price(x, sel)['min_odds']:g}-1 or better)" for x in overlays))
            add("WIN", [[x["pgm"] for x in overlays]])
        else:
            W.append("no WIN bet in a contentious race without an overlay; use the A/B spread in the Pick 3 / Pick 4")
    if leg.get("price_leg") and fav and fav != a:
        over = [k for k in (a, b) if k != fav]
        under = list(dict.fromkeys(k for k in (a, b, c, fav) if k))   # ordered, no duplicates
        W.append(f"favourite {hs(fav)} looks beatable (H5): EXACTA {hs(*over)} over {hs(*under)} - chalk underneath only, never on top")
        add("EXACTA", [over, under])
    if leg.get("A") and nxt and (nxt.get("leg") or {}).get("A"):
        na = nxt["leg"]["A"]
        du = float((units or {}).get("DOUBLE", DEFAULT_UNITS["DOUBLE"]))
        W.append(f"DAILY DOUBLE {hs(*leg['A'])} with R{nxt['race_no']} {hs(*na)} ({len(set(leg['A'])) * len(set(na))} x ${du:g})")
        add("DOUBLE", [list(leg["A"]), list(na)], races=[r["race_no"], nxt["race_no"]])
    return W


# ----------------------------------------------------------------------------
# Reporting
# ----------------------------------------------------------------------------
def value_text(s: dict) -> str:
    """'overlay +45%' / 'underlay -30%' / 'fair' / '-' (no morning line)."""
    v = s.get("value")
    if not v:
        return "-"
    if v["label"] == "fair" or v.get("edge") is None:
        return v["label"]
    return f"{v['label']} {v['edge']:+.0%}"


def value_text(s: dict) -> str:
    """'overlay +45%' / 'underlay -30%' / 'fair' / '-' (no morning line)."""
    v = s.get("value")
    if not v:
        return "-"
    if v["label"] == "fair" or v.get("edge") is None:
        return v["label"]
    return f"{v['label']} {v['edge']:+.0%}"


def format_summary(result: dict) -> str:
    """The bets only: per race the top three ranked horses, the primary play and the other suggested wagers,
    then the recommended Pick 3 / Pick 4 tickets.  No rule detail."""
    L = ["## Wagering summary", ""]
    for r in result["races"]:
        names = {s["pgm"]: s for s in r["sheets"]}
        live = [s for s in r["sheets"] if not s["eliminated"] and not s["flags"]]
        leg = r.get("leg") or {}
        alts = f" (+{len(r['alternates'])} also-eligible or main-track-only (AE/MTO))" if r.get("alternates") else ""
        L.append(f"### Race {r['race_no']}: {r['class_text']}  {r['distance_text']} ({r['surface']})  field {r['field_size']}{alts}  — confidence {r['confidence']}")
        L.append("")
        L.append("| Rank | # | Horse | Morning line (ML) | Score | Win chance | Break-even odds | Value | Grade |")
        L.append("|---|---|---|---|---|---|---|---|---|")
        for i, s in enumerate(live[:3], 1):
            grade = "A" if s["pgm"] in leg.get("A", []) else ("B" if s["pgm"] in leg.get("B", []) else "-")
            L.append(f"| {i} | {s['pgm']} | {s['name']} | {s['ml_odds']} | {s['score']:.1f} | {s['win_prob']:.0%} | {s['fair_odds']} | {value_text(s)} | {grade} |")
        play = ", ".join(f"#{p} {names[p]['name']} ({names[p]['ml_odds']})" for p in r["picks"]) or "PASS"
        L.append("")
        L.append(f"**Primary play:** {play} — {r['bet_structure']}")
        L.append("")
        L.append("Other wagers:")
        for w in r.get("other_wagers", []):
            L.append(f"- {w}")
        L.append("")
    mr = result.get("multirace") or {}
    for key in ("pick3", "pick4"):
        rec = (mr.get(key) or {}).get("recommended")
        if not rec:
            continue
        L.append(f"**{rec['name']}** — ${rec['cost']:.2f} total (${rec['base']:.2f} base), hit probability est. {rec['hit_prob']:.0%} "
                 f"(tracked, not counted as a bet until the sequences have a record)")
        for t in rec["tickets"]:
            L.append(f"- {t['name']}: " + " / ".join(",".join(x) for x in t["legs"]) + f"  (${t['cost']:.2f})")
        L.append("")
    return "\n".join(L)


def format_report(result: dict, detail: int = 1) -> str:
    L = []
    L.append(f"# {result.get('track')} — {result.get('date')}  (picks generated by rules engine; track profile: {result.get('track_profile', 'default')})")
    L.append("")
    L.append(format_summary(result))
    if detail <= 0:
        return "\n".join(L)
    L.append("## Race details")
    L.append("")
    for r in result["races"]:
        alts = f" (+{len(r['alternates'])} also-eligible or main-track-only (AE/MTO): #{', #'.join(r['alternates'])})" if r.get("alternates") else ""
        L.append(f"## Race {r['race_no']}: {r['class_text']}  {r['distance_text']} ({r['surface']})  field {r['field_size']}{alts}  pars {r['pars']}")
        L.append(f"Pace shape: {r['pace_shape']} (early types: {r['num_early']}" + (f", lone speed #{r['lone_speed']}" if r["lone_speed"] else "") + ")")
        names = {s["pgm"]: s for s in r["sheets"]}
        L.append(f"**PLAY: {', '.join('#' + p + ' ' + names[p]['name'] + ' (' + str(names[p]['ml_odds']) + ')' for p in r['picks'])}**  — {r['bet_structure']}")
        L.append(f"Confidence: {r['confidence']} — {r['selection_note']}")
        rv = r.get("research")
        if rv:
            L.append(f"Research (model {rv['model_status']}; heuristic, not a validated edge): anchor = {rv.get('anchor_source') or 'none'}"
                     + (f"; live market: {rv['q_reason']}" if rv.get("q_reason") else "; live market in use")
                     + f"; every single-horse wager is {'NO_BET' if rv['model_status'] != 'VALIDATED' else 'gated'} in the research layer")
        L.append("")
        tf_on = any(s.get("timeform") for s in r["sheets"])
        tfcol = " Timeform (TF) rank / Top Fig |" if tf_on else ""
        L.append(f"| Rank | # | Horse | Morning line (ML) | Style / speed points | Prime Power (PP) | Score | Win % | Break-even / minimum odds | Value |{tfcol} Top reasons |")
        L.append("|---|---|---|---|---|---|---|---|---|---|" + ("---|" if tf_on else "") + "---|")
        if r.get("surface_switch"):
            L.insert(len(L) - 2, f"Off the turf: scored as {r['surface_switch']['to']} (Equibase changes page).")
        if (r.get("inputs") or {}).get("pools_not_offered"):
            L.insert(len(L) - 2, f"Pools not offered (Equibase): {', '.join(r['inputs']['pools_not_offered'])}.")
        rd = r.get("racing_dudes")
        if rd and rd.get("order"):
            L.insert(len(L) - 2, "Racing Dudes (benchmark, not read by any rule): " + " / ".join(f"{rd['roles'].get(p, '')} #{p}" for p in rd["order"])
                     + (" · Likely Winner" if rd.get("likely_winner") else "") + (" · Best Value" if rd.get("best_value") else "") + ".")
        for s in r["sheets"]:
            hits = sorted([h for h in s["hits"] if h["points"] and not h.get("value")], key=lambda h: -abs(h["points"]))
            top = "; ".join(f"{h['note'][:90]} ({h['rule']}, {h['points']:+.1f})" for h in hits[:4 if detail else 2])
            elim = " **ELIM**" if s["eliminated"] else ""
            flag = (" [" + "; ".join(s["flags"]) + "]") if s["flags"] else ""
            rk = s['rank'] if s['rank'] is not None else f"({s['conditional_rank']})"
            tf = s.get("timeform") or {}
            tfc = (f" {tf.get('rank') if tf.get('rank') is not None else '-'}/{tf.get('top_fig') if tf.get('top_fig') is not None else '-'} |" if tf_on else "")
            L.append(f"| {rk} | {s['pgm']} | {s['name']}{elim}{flag} | {s['ml_odds']} | {s['run_style']}/{s['speed_pts']} | {s['prime_power']} | {s['score']:.1f} | {s['win_prob']:.0%} | {s['fair_odds']}{'' if s.get('min_win_odds') is None else ' / ' + format(s['min_win_odds'], 'g')} | {value_text(s)} |{tfc} {top} |")
        L.append("")
        if detail >= 2:
            for s in r["sheets"]:
                L.append(f"### #{s['pgm']} {s['name']} — {s['score']:.1f}")
                for h in s["hits"]:
                    L.append(f"- {h['note']} ({h['rule']} {h['name']}, {h['points']:+.2f})")
                L.append("")
    if result.get("multirace"):
        L.append(MR.format_multirace(result["multirace"], result, detail))
    return "\n".join(L)


def rules_doc() -> str:
    L = ["# Handicapping rule catalog", "", "Points = factor × weight. Weights are defaults; override in rules_config.json.", ""]
    cats = defaultdict(list)
    for rl in R.RULES:
        cats[rl.category].append(rl)
    for cat, rls in cats.items():
        L.append(f"## {cat.title()}")
        L.append("")
        L.append("| Id | Rule | Weight | Definition |")
        L.append("|---|---|---|---|")
        for rl in rls:
            L.append(f"| {rl.id} | {rl.name} | {rl.weight}{' (hard)' if rl.hard else ''} | {' '.join(rl.doc.split())} |")
        L.append("")
    L.append("## Horizontal (Pick 3 / Pick 4 construction)")
    L.append("")
    L.append("These rules grade legs and build tickets from the scored races (handicapper/multirace.py); "
             "thresholds live in rules_config.json -> multirace.")
    L.append("")
    L.append("| Id | Rule | Definition |")
    L.append("|---|---|---|")
    for rl in MR.HRULES:
        L.append(f"| {rl.id} | {rl.name} | {' '.join(rl.doc.split())} |")
    L.append("")
    return "\n".join(L)
