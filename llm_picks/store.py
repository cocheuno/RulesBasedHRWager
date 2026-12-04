"""data/out/<card>.llm.json: one card's LLM picks, as submitted and as answered.

  status        submitted (in a batch, waiting) | done | error
  model, effort, prompt_version, batch_id, custom_id, submitted_at_utc, answered_at_utc
  results_on_file_at_submit   a label, like the engine's clock: the request is blind either way
  input_sha256  the input text's hash (the text itself holds Brisnet data and is not kept)
  fields        {race_no: [program numbers that run]}
  races         {race_no: {probs, win, place, show, exacta, trifecta, double_with_next, reason, warnings}}
  usage         token counts from the response

The LLM is a benchmark like Racing Dudes: no rule reads it.
"""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime, timezone

from .prompt import LIMITS, combos


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def record_path(out_dir: str, card: str) -> str:
    return os.path.join(out_dir, f"{card}.llm.json")


def load_record(out_dir: str, card: str) -> dict | None:
    p = record_path(out_dir, card)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def save_record(out_dir: str, card: str, rec: dict) -> str:
    os.makedirs(out_dir, exist_ok=True)
    p = record_path(out_dir, card)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1, ensure_ascii=False)
    return p


def _legs(raw, field: set, n: int, limit: int, what: str, warn: list, next_field: set | None = None) -> list[list[str]]:
    if not raw:
        return []
    if len(raw) != n:
        warn.append(f"{what}: {len(raw)} legs, expected {n}; not bet")
        return []
    fields = [field, next_field] if n == 2 and next_field is not None else [field] * n
    legs = []
    for leg, fld in zip(raw, fields):
        keep = [str(p).strip().upper() for p in leg if str(p).strip().upper() in (fld or set())]
        if len(keep) < len(leg):
            warn.append(f"{what}: dropped {sorted(set(map(str, leg)) - set(keep))} (not in the field)")
        legs.append(list(dict.fromkeys(keep)))
    c = combos(legs)
    if not c:
        return []
    if c > limit:
        warn.append(f"{what}: {c} combinations, over the {limit} asked for (bet as written)")
    return legs


def parse_answer(answer: dict, fields: dict) -> dict:
    """The model's JSON answer checked against the fields: probabilities renormalised over the runners (a runner it
    left out gets 0), picks and ticket horses that are not running dropped, each change written to `warnings`."""
    out = {}
    fields = {int(k): [str(p).upper() for p in v] for k, v in fields.items()}
    for r in answer.get("races", []):
        rn = int(r.get("race_no", 0))
        if rn not in fields:
            continue
        fld, warn = set(fields[rn]), []
        probs = {}
        for x in r.get("win_probabilities") or []:
            p = str(x.get("pgm", "")).strip().upper()
            if p in fld:
                probs[p] = probs.get(p, 0.0) + max(0.0, float(x.get("p") or 0.0))
            else:
                warn.append(f"probability for #{p}, not in the field")
        missing = [p for p in fields[rn] if p not in probs]
        if missing:
            warn.append(f"no probability for {missing}: 0")
        z = sum(probs.values())
        if z <= 0:
            warn.append("no usable probabilities")
            probs = {}
        else:
            if abs(z - 1.0) > 0.02:
                warn.append(f"probabilities summed to {z:.3f}; renormalised")
            probs = {p: round(probs.get(p, 0.0) / z, 4) for p in fields[rn]}
        pick = {}
        for k in ("win", "place", "show"):
            v = str(r.get(k) or "").strip().upper()
            pick[k] = v if v in fld else None
            if v and v not in fld:
                warn.append(f"{k} pick #{v} not in the field")
        nxt = set(fields.get(rn + 1, [])) if (rn + 1) in fields else None
        out[str(rn)] = {"probs": probs, **pick,
                        "exacta": _legs(r.get("exacta"), fld, 2, LIMITS["exacta_combos"], "exacta", warn),
                        "trifecta": _legs(r.get("trifecta"), fld, 3, LIMITS["trifecta_combos"], "trifecta", warn),
                        "double_with_next": (_legs(r.get("double_with_next"), fld, 2, LIMITS["double_combos"], "double", warn, nxt)
                                             if nxt is not None else []),
                        "reason": str(r.get("reason") or "")[:600], "warnings": warn}
    return out


def overlay(picks: dict | None, rec: dict | None) -> dict | None:
    """A copy of a picks dict with race["llm"] = {order, probs, ...} from a done record (benchmark only)."""
    if not picks or not rec or rec.get("status") != "done" or not rec.get("races"):
        return picks
    out = copy.deepcopy(picks)
    for race in out.get("races", []):
        x = rec["races"].get(str(race["race_no"]))
        if not x:
            continue
        order = [p for p in (x.get("win"), x.get("place"), x.get("show")) if p]
        race["llm"] = {"order": list(dict.fromkeys(order)), "win": x.get("win"), "probs": x.get("probs") or {},
                       "model": rec.get("model"), "prompt_version": rec.get("prompt_version")}
    out["llm_record"] = {"model": rec.get("model"), "effort": rec.get("effort"), "answered_at_utc": rec.get("answered_at_utc")}
    return out


def card_overlay(out_dir: str, card: str, picks: dict | None) -> dict | None:
    return overlay(picks, load_record(out_dir, card))


def llm_wagers(rec: dict | None, field_of) -> tuple[list[dict], set]:
    """The LLM's bets as written: win / place / show on its picks, its exacta, trifecta and double tickets.
    field_of(race_no) -> set of program numbers running in the composite (scratches after submission drop out)."""
    from handicapper.wagering import make_wager
    W, races = [], set()
    if not rec or rec.get("status") != "done":
        return W, races
    model = rec.get("model") or "LLM"
    for k, x in sorted(rec.get("races", {}).items(), key=lambda kv: int(kv[0])):
        rn = int(k)
        fld = field_of(rn)
        if not fld:
            continue
        races.add(rn)
        for t, key in (("WIN", "win"), ("PLACE", "place"), ("SHOW", "show")):
            if x.get(key) in fld:
                W.append(make_wager(t, [[x[key]]], False, f"{model} {t.lower()} #{x[key]}", "llm", rn))
        for t, key in (("EXACTA", "exacta"), ("TRIFECTA", "trifecta")):
            legs = [[p for p in leg if p in fld] for leg in x.get(key) or []]
            if legs and all(legs) and combos(legs):
                W.append(make_wager(t, legs, False, f"{model} {t.lower()} {' / '.join(','.join(l) for l in legs)}", "llm", rn))
        d = x.get("double_with_next") or []
        nf = field_of(rn + 1)
        if len(d) == 2 and nf:
            legs = [[p for p in d[0] if p in fld], [p for p in d[1] if p in nf]]
            if all(legs):
                W.append(make_wager("DOUBLE", legs, False, f"{model} double R{rn}-R{rn + 1}", "llm", rn + 1, [rn, rn + 1]))
    return W, races
