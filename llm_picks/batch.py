"""Submit cards to the Message Batches API and collect the answers (50% of the standard price; most batches finish
within an hour, at most 24 hours).

    python -m llm_picks submit --date 2026-12-05      # every card of that date with a picks run
    python -m llm_picks submit --cards cdx1205y gpx1205y [--force]
    python -m llm_picks collect                       # fetch every finished batch
    python -m llm_picks status

Credentials: `ant auth login` (a Claude Console account; the SDK reads the profile itself), or ANTHROPIC_API_KEY in
the environment or in the repository's .env file (never committed).  Settings: rules_config.json -> llm (model, effort, max_tokens).
"""
from __future__ import annotations

import glob
import json
import os
from collections import defaultdict

from . import prompt as P
from .store import load_record, now_utc, parse_answer, save_record

DEFAULT_LLM = {"model": "claude-opus-5-5", "effort": "high", "max_tokens": 32000}


def settings(cfg: dict | None) -> dict:
    return dict(DEFAULT_LLM, **((cfg or {}).get("llm") or {}))


def client_from_env(root: str | None = None):
    """The Anthropic client.  Credentials, first found: ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN in the environment,
    ANTHROPIC_API_KEY in the repository's .env (like the tote key), else the `ant auth login` profile the SDK reads
    itself.  The key is never printed or stored."""
    import anthropic
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        from carovex.tote import PLACEHOLDER_KEYS, _env_file_value
        k = (_env_file_value(root, "ANTHROPIC_API_KEY") or "").strip()
        if k and k.lower() not in PLACEHOLDER_KEYS and not k.lower().startswith("your-"):
            return anthropic.Anthropic(api_key=k)
    return anthropic.Anthropic()


def _load(path: str) -> dict | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def request_for(root: str, card: str, cfg: dict | None) -> tuple[dict, dict] | None:
    """(params, meta) for one card, or None when it has no card.json or no picks run yet."""
    out = os.path.join(root, "data", "out")
    cj, pj = _load(os.path.join(out, f"{card}.card.json")), _load(os.path.join(out, f"{card}.picks.json"))
    if not cj or not pj:
        return None
    text, fields = P.card_text(cj, pj)
    if not fields:
        return None
    s = settings(cfg)
    params = {"model": s["model"], "max_tokens": int(s["max_tokens"]), "system": P.SYSTEM,
              "output_config": {"effort": s["effort"], "format": {"type": "json_schema", "schema": P.SCHEMA}},
              "messages": [{"role": "user", "content": text}]}
    meta = {"card": card, "track": cj.get("track"), "track_code": cj.get("track_code"), "date": cj.get("date"),
            "model": s["model"], "effort": s["effort"], "prompt_version": P.PROMPT_VERSION, "input_sha256": P.input_hash(text),
            "input_chars": len(text), "fields": {str(k): v for k, v in fields.items()},
            "results_on_file_at_submit": os.path.exists(os.path.join(root, "results", f"{card}.results.json"))}
    return params, meta


def cards_of_date(root: str, date: str) -> list[str]:
    out = []
    for p in sorted(glob.glob(os.path.join(root, "data", "out", "*.picks.json"))):
        d = _load(p) or {}
        if str(d.get("date")) == str(date):
            out.append(os.path.basename(p).split(".")[0])
    return out


def submit(root: str, cards: list[str], cfg: dict | None = None, client=None, force: bool = False) -> dict:
    """One batch request per card (custom_id = the card code).  A card already done or waiting is skipped unless
    force.  Returns {batch_id, submitted: [...], skipped: {card: reason}}."""
    from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
    from anthropic.types.messages.batch_create_params import Request
    out = os.path.join(root, "data", "out")
    reqs, metas, skipped = [], {}, {}
    for card in cards:
        rec = load_record(out, card)
        if rec and rec.get("status") in ("done", "submitted") and not force:
            skipped[card] = f"already {rec['status']}"
            continue
        built = request_for(root, card, cfg)
        if not built:
            skipped[card] = "no card.json or no picks run yet"
            continue
        params, meta = built
        reqs.append(Request(custom_id=card, params=MessageCreateParamsNonStreaming(**params)))
        metas[card] = meta
    if not reqs:
        return {"batch_id": None, "submitted": [], "skipped": skipped}
    client = client or client_from_env(root)
    batch = client.messages.batches.create(requests=reqs)
    for card, meta in metas.items():
        save_record(out, card, dict(meta, status="submitted", batch_id=batch.id, custom_id=card, submitted_at_utc=now_utc()))
    return {"batch_id": batch.id, "submitted": sorted(metas), "skipped": skipped}


def _text_of(message) -> str:
    return next((b.text for b in message.content if getattr(b, "type", None) == "text"), "")


def collect(root: str, client=None) -> dict:
    """Fetch every finished batch that has cards waiting; write each card's answer or error."""
    out = os.path.join(root, "data", "out")
    waiting = defaultdict(list)
    for p in glob.glob(os.path.join(out, "*.llm.json")):
        rec = _load(p) or {}
        if rec.get("status") == "submitted" and rec.get("batch_id"):
            waiting[rec["batch_id"]].append(rec["card"])
    if not waiting:
        return {"done": [], "errors": {}, "pending": {}}
    client = client or client_from_env(root)
    done, errors, pending = [], {}, {}
    for bid, cards in waiting.items():
        b = client.messages.batches.retrieve(bid)
        if b.processing_status != "ended":
            pending[bid] = {"status": b.processing_status, "cards": sorted(cards)}
            continue
        seen = set()
        for res in client.messages.batches.results(bid):
            card = res.custom_id
            rec = load_record(out, card)
            if not rec or rec.get("batch_id") != bid:
                continue
            seen.add(card)
            kind = res.result.type
            if kind != "succeeded":
                why = kind if kind != "errored" else f"errored: {getattr(res.result, 'error', '')}"[:500]
                save_record(out, card, dict(rec, status="error", error=why, answered_at_utc=now_utc()))
                errors[card] = why
                continue
            msg = res.result.message
            usage = {k: getattr(msg.usage, k, None) for k in ("input_tokens", "output_tokens")}
            if msg.stop_reason != "end_turn":
                why = f"stop_reason {msg.stop_reason}" + (f" ({msg.stop_details.category})" if getattr(msg, "stop_details", None) else "")
                save_record(out, card, dict(rec, status="error", error=why, usage=usage, answered_at_utc=now_utc()))
                errors[card] = why
                continue
            try:
                answer = json.loads(_text_of(msg))
            except ValueError as e:
                save_record(out, card, dict(rec, status="error", error=f"unreadable answer: {e}", usage=usage, answered_at_utc=now_utc()))
                errors[card] = "unreadable answer"
                continue
            races = parse_answer(answer, rec.get("fields") or {})
            save_record(out, card, dict(rec, status="done", races=races, usage=usage, answered_at_utc=now_utc(),
                                        model_served=getattr(msg, "model", None)))
            done.append(card)
        for card in set(cards) - seen:
            rec = load_record(out, card)
            save_record(out, card, dict(rec, status="error", error="not in the batch results", answered_at_utc=now_utc()))
            errors[card] = "not in the batch results"
    return {"done": sorted(done), "errors": errors, "pending": pending}


def status(root: str) -> list[dict]:
    rows = []
    for p in sorted(glob.glob(os.path.join(root, "data", "out", "*.llm.json"))):
        r = _load(p) or {}
        rows.append({k: r.get(k) for k in ("card", "status", "model", "batch_id", "submitted_at_utc", "answered_at_utc", "error")}
                    | {"races": len(r.get("races") or {})})
    return rows


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m llm_picks", description="LLM picks through the Message Batches API")
    ap.add_argument("cmd", choices=["submit", "collect", "status"])
    ap.add_argument("--date"); ap.add_argument("--cards", nargs="*"); ap.add_argument("--force", action="store_true")
    ap.add_argument("--root", default=os.getcwd())
    a = ap.parse_args(argv)
    cfg = _load(os.path.join(a.root, "rules_config.json")) or {}
    if a.cmd == "submit":
        cards = a.cards or (cards_of_date(a.root, a.date) if a.date else [])
        if not cards:
            ap.error("give --date YYYY-MM-DD or --cards ...")
        r = submit(a.root, cards, cfg, force=a.force)
        print(f"batch {r['batch_id']}: submitted {', '.join(r['submitted']) or 'nothing'}"
              + "".join(f"\n  skipped {c}: {why}" for c, why in r["skipped"].items()))
    elif a.cmd == "collect":
        r = collect(a.root)
        print(f"done: {', '.join(r['done']) or 'none'}" + "".join(f"\n  error {c}: {w}" for c, w in r["errors"].items())
              + "".join(f"\n  batch {b} still {v['status']}: {', '.join(v['cards'])}" for b, v in r["pending"].items()))
    else:
        for row in status(a.root):
            print(row)
    return 0
