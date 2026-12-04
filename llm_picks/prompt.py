"""The LLM's input for one card: the pre-race past performances in plain text, and the answer it must return.

Blind by construction:
  * only what is public before the races: the parsed PPs (card.json), the morning line, the scratches, also-eligible
    status and the morning track condition from the card's latest run - never a chart, a result, the engine's scores
    or opinion, Racing Dudes or Timeform;
  * no horse names and no calendar dates (past races are "N days before today"), so a model cannot connect a race to
    a result it may have read about;
  * no tools: the request carries no web search, so a run made after the races cannot look anything up.
"""
from __future__ import annotations

import hashlib
from datetime import date as _date

PROMPT_VERSION = "llm-1"

LIMITS = {"exacta_combos": 6, "trifecta_combos": 12, "double_combos": 6}

SYSTEM = f"""You are an expert thoroughbred handicapper. You will be given the past performances for every race on one \
card, already scratched down to the horses that run. Handicap each race independently from the data given and \
nothing else: you have no other information about these horses, and the races have not been run.

For each race return:
- win_probabilities: your probability that each listed horse wins, for every horse in the field, summing to 1. Be \
calibrated: a horse you give 0.25 should win about one race in four. The morning line is the public's opinion; use \
it as one input among many, not as the answer.
- win, place, show: the program number you would bet to win, to place and to show (one horse each; they may repeat).
- exacta: a straight exacta ticket as legs [[first-place horses], [second-place horses]], at most \
{LIMITS['exacta_combos']} combinations ($1 each); [] for no exacta.
- trifecta: legs [[first], [second], [third]], at most {LIMITS['trifecta_combos']} combinations ($0.50 each); [] for none.
- double_with_next: a daily double with the next race on the card as legs [[this race], [next race]], at most \
{LIMITS['double_combos']} combinations ($1 each); [] for none and always [] for the last race.
- reason: one or two sentences on the main factor.

A combination repeats no horse (a horse in two exacta legs counts once per order). Use program numbers exactly as \
written. Answer every race listed."""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["races"],
    "properties": {"races": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["race_no", "win_probabilities", "win", "place", "show", "exacta", "trifecta", "double_with_next", "reason"],
        "properties": {
            "race_no": {"type": "integer"},
            "win_probabilities": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["pgm", "p"],
                                                             "properties": {"pgm": {"type": "string"}, "p": {"type": "number"}}}},
            "win": {"type": "string"}, "place": {"type": "string"}, "show": {"type": "string"},
            "exacta": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
            "trifecta": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
            "double_with_next": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
            "reason": {"type": "string"},
        }}}},
}


def _days_before(d: str | None, today: _date | None) -> str:
    try:
        return f"{(today - _date.fromisoformat(str(d)[:10])).days}d ago" if today and d else "?"
    except ValueError:
        return "?"


def _rec(r: dict | None) -> str:
    if not r or not r.get("starts"):
        return "0 starts"
    best = f", best fig {r['best_speed']}" if r.get("best_speed") is not None else ""
    return f"{r['starts']}: {r.get('win', 0)}-{r.get('place', 0)}-{r.get('show', 0)}{best}"


def _call(c: dict | None) -> str:
    if not c or not c.get("pos"):
        return "-"
    lg = c.get("lengths")
    return f"{c['pos']}" + (f"/{lg:g}" if lg else "")


def _pp_line(p: dict, today: _date | None) -> str:
    parts = [_days_before(p.get("date"), today), str(p.get("track") or ""), str(p.get("distance_text") or ""),
             str(p.get("surface") or ""), str(p.get("track_condition") or ""), str(p.get("race_type") or p.get("race_type_raw") or "")]
    figs = f"E1 {p.get('e1')} E2 {p.get('e2')} LP {p.get('lp')} speed {p.get('speed')}"
    calls = " ".join(_call(p.get(k)) for k in ("start", "call1", "call2", "stretch", "finish"))
    tail = (f"post {p.get('post')}, field {p.get('field_size')}, odds {p.get('odds')}" + (" (fav)" if p.get("favorite") else "")
            + (", claimed" if p.get("claimed") else "") + f", class rating {p.get('class_rating')}, race rating {p.get('race_rating')}")
    return f"    {' '.join(x for x in parts if x)} | {figs} | calls {calls} | finished {p.get('finish_pos')} beaten {p.get('beaten_lengths')} | {tail} | {p.get('comment') or ''}"


def _work(w: dict) -> str:
    return (f"{w.get('distance_furlongs'):g}f {w.get('time')} {w.get('type') or ''} {w.get('condition') or ''}"
            + (f" {w.get('rank')}/{w.get('of')}" if w.get("rank") else "") + (" bullet" if w.get("bullet") else "")).strip()


def _stats(rows: list | None, n: int = 4) -> str:
    return "; ".join(f"{s.get('category')}: {s.get('starts')} starts {s.get('win_pct')}% win, ROI {s.get('roi')}" for s in (rows or [])[:n])


def horse_text(h: dict, today: _date | None) -> str:
    L = [f"  #{h['pgm']}  ML {h.get('ml_odds') or 'none'}  post {h.get('post')}  {h.get('age')}yo {h.get('sex') or ''}  "
         f"{h.get('weight')} lb  run style {h.get('run_style')} (speed points {h.get('speed_pts')})  Prime Power {h.get('prime_power')}"
         + (f" (rank {h['prime_power_rank']})" if h.get("prime_power_rank") else "")]
    flags = [x for x in (("first-time starter" if h.get("first_time_starter") else ""), ("first Lasix" if h.get("first_lasix") else ""),
                         (f"blinkers {h['blinkers_change']}" if h.get("blinkers_change") else ""),
                         (f"{h['days_since_last']} days since last race" if h.get("days_since_last") is not None else ""),
                         (f"claim price {h['claim_price']}" if h.get("claim_price") else "")) if x]
    if flags:
        L.append("    " + "; ".join(flags))
    rc = h.get("records") or {}
    L.append(f"    record life {_rec(rc.get('life'))}; dirt {_rec(rc.get('fst'))}; turf {_rec(rc.get('trf'))}; distance {_rec(rc.get('dis'))}; "
             f"this track {_rec(rc.get('track'))}")
    tm, jm = h.get("trainer_meet") or {}, h.get("jockey_meet") or {}
    L.append(f"    trainer {h.get('trainer')} (meet {tm.get('starts', '?')} starts {tm.get('win_pct', '?')}% win; {_stats(h.get('trainer_stats'))}); "
             f"jockey {h.get('jockey')} (meet {jm.get('starts', '?')} starts {jm.get('win_pct', '?')}% win)")
    if h.get("positives") or h.get("negatives"):
        L.append(f"    Brisnet comments: + {'; '.join(h.get('positives') or []) or 'none'} | - {'; '.join(h.get('negatives') or []) or 'none'}")
    ped = h.get("pedigree_stats") or {}
    if ped and (h.get("first_time_starter") or (h.get("lifetime_starts") or 0) < 3):
        fmt = lambda d: ", ".join(f"{k} {v}" for k, v in (d or {}).items()) or "n/a"
        L.append(f"    pedigree: sire ({fmt(ped.get('sire'))}); dam sire ({fmt(ped.get('dam_sire'))}); dam ({fmt(ped.get('dam'))})")
    pps = h.get("pp") or []
    if pps:
        L.append(f"    last {min(len(pps), 8)} races (newest first):")
        L += [_pp_line(p, today) for p in pps[:8]]
    wk = h.get("workouts") or []
    if wk:
        L.append("    workouts: " + "; ".join(_work(w) for w in wk[:5]))
    return "\n".join(L)


def race_text(race: dict, running: list[str], run_race: dict | None, today: _date | None) -> str:
    inp = (run_race or {}).get("inputs") or {}
    sw = (run_race or {}).get("surface_switch")
    surface = (sw or {}).get("to") or race.get("surface")
    head = [f"RACE {race['race_no']}: {race.get('distance_text')} {surface}"
            + (" (moved off the turf)" if sw else "") + f", {race.get('class_text') or ''}, purse {race.get('purse')}"
            + (f", claiming {race['claiming_price']}" if race.get("claiming_price") else "") + f", {race.get('age_text') or ''} {race.get('sex_text') or ''}".rstrip()]
    if race.get("conditions"):
        head.append(f"conditions: {race['conditions']}")
    if inp.get("track_condition_morning") or (run_race or {}).get("track_condition_morning"):
        head.append(f"track condition this morning: {inp.get('track_condition_morning') or run_race.get('track_condition_morning')}")
    if race.get("pars"):
        head.append(f"par figures for this race: {race['pars']}")
    b = (race.get("bias") or {}).get("meet") or {}
    if b.get("runstyle"):
        head.append("meet bias (run style impact): " + ", ".join(f"{k} {v.get('impact')}" for k, v in b["runstyle"].items())
                    + "; post: " + ", ".join(f"{k} {v.get('impact')}" for k, v in (b.get("post") or {}).items()))
    by = {h["pgm"]: h for h in race.get("horses", [])}
    field = [by[p] for p in running if p in by]
    head.append(f"FIELD ({len(field)} runners):")
    return "\n".join(head + [horse_text(h, today) for h in field])


def card_text(card: dict, run: dict) -> tuple[str, dict[int, list[str]]]:
    """The user message for one card, and the field per race (program numbers that run).  `run` is the card's latest
    picks.json: its sheets say who runs (scratches applied, also-eligibles not drawn in left out)."""
    try:
        today = _date.fromisoformat(str(card.get("date"))[:10])
    except ValueError:
        today = None
    runs = {r["race_no"]: r for r in run.get("races", [])}
    fields, blocks = {}, []
    for race in card.get("races", []):
        rr = runs.get(race["race_no"])
        if not rr:
            continue
        from handicapper.results import _pgm_key
        # program-number order: the run's sheets are in the engine's rank order, which must not reach the LLM
        running = sorted((s["pgm"] for s in rr.get("sheets", []) if not s.get("flags")), key=_pgm_key)
        if len(running) < 2:
            continue
        fields[race["race_no"]] = running
        blocks.append(race_text(race, running, rr, today))
    text = (f"Track: {card.get('track')} ({card.get('track_code')}). {len(blocks)} races; handicap each one.\n\n" + "\n\n".join(blocks))
    return text, fields


def input_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def combos(legs: list[list[str]]) -> int:
    """Distinct combinations a straight ticket covers (no horse twice in one combination)."""
    from itertools import product
    return sum(1 for c in product(*legs) if len(set(c)) == len(c)) if legs and all(legs) else 0
