"""LLM picks through the Message Batches API, with a fake client (no network, no spend): the request is blind (no
horse names, no dates, no engine order, no results), the answer is checked against the field, and the LLM is scored
beside the engine and Racing Dudes - back-test, comparison by bet type, evaluation and data watch."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
os.environ["RACEDESK_WEATHER"] = "off"; os.environ["RACEDESK_TOTE"] = "off"

from synthetic_card import build_card                                   # noqa: E402
from llm_picks import prompt as P                                       # noqa: E402
from llm_picks.store import load_record, parse_answer                   # noqa: E402


def answer_for(fields: dict, bad_pick: bool = False) -> dict:
    races = []
    for rn, fld in sorted(fields.items(), key=lambda kv: int(kv[0])):
        n = len(fld)
        probs = [{"pgm": p, "p": (2.0 if i == 0 else 1.0) / (n + 1)} for i, p in enumerate(fld)]
        nxt = fields.get(str(int(rn) + 1))
        races.append({"race_no": int(rn), "win_probabilities": probs, "win": "99" if (bad_pick and rn == "1") else fld[0],
                      "place": fld[1], "show": fld[2], "exacta": [[fld[0]], fld[1:3]], "trifecta": [[fld[0]], fld[1:3], fld[1:4]],
                      "double_with_next": [[fld[0]], nxt[:2]] if nxt else [], "reason": "synthetic"})
    return {"races": races}


class FakeBatches:
    def __init__(self, stop_reason="end_turn", ended=True, bad_pick=False):
        self.created, self.stop_reason, self.ended, self.bad_pick = [], stop_reason, ended, bad_pick

    def create(self, requests):
        self.created.append(requests)
        return NS(id=f"msgbatch_{len(self.created)}")

    def retrieve(self, bid):
        return NS(processing_status="ended" if self.ended else "in_progress")

    def results(self, bid):
        for req in self.created[int(bid.split("_")[1]) - 1]:
            text = req["params"]["messages"][0]["content"]
            fields = {}
            for rn, body in re.findall(r"(?:^|\n)RACE (\d+):(.*?)(?=\nRACE \d+:|\Z)", text, re.S):
                fields[rn] = re.findall(r"^  #(\w+)  ML", body, re.M)
            msg = NS(content=[NS(type="thinking", thinking=""), NS(type="text", text=json.dumps(answer_for(fields, self.bad_pick)))],
                     stop_reason=self.stop_reason, stop_details=NS(category="general_harms") if self.stop_reason == "refusal" else None,
                     usage=NS(input_tokens=12000, output_tokens=3000), model="claude-opus-5-5")
            yield NS(custom_id=req["custom_id"], result=NS(type="succeeded", message=msg))


class FakeClient:
    def __init__(self, **kw):
        self.messages = NS(batches=FakeBatches(**kw))


class TestPrompt(unittest.TestCase):
    def test_blind_and_in_program_order(self):
        from handicapper.pipeline import run_card
        card = build_card()
        run = run_card(build_card(), config_path=os.path.join(ROOT, "rules_config.json"), multirace=False)["result"]
        text, fields = P.card_text(card, run)
        names = {h["name"] for r in card["races"] for h in r["horses"]}
        self.assertFalse([n for n in names if n in text], "no horse names reach the LLM")
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}", text), "no calendar dates")
        self.assertNotIn("score", text.lower()); self.assertNotIn("racing dudes", text.lower())
        for rn, fld in fields.items():
            self.assertEqual(fld, sorted(fld, key=lambda p: (int(re.match(r"\d+", p).group()), p)), "program-number order, not the engine's rank")
        self.assertEqual(P.combos([["1"], ["1", "2", "3"]]), 2); self.assertEqual(P.combos([["1", "2"], ["1", "2"], ["1", "2", "3"]]), 2)

    def test_parse_answer_checks_the_field(self):
        fields = {"1": ["1", "2", "3", "4"], "2": ["1", "2", "3"]}
        a = answer_for(fields)
        a["races"][0]["win_probabilities"].append({"pgm": "9", "p": 0.5})          # not running
        a["races"][0]["place"] = "9"
        a["races"][0]["exacta"] = [["1", "2", "3"], ["1", "2", "3", "4"]]            # 9 combinations, over 6
        out = parse_answer(a, fields)
        r1 = out["1"]
        self.assertAlmostEqual(sum(r1["probs"].values()), 1.0, places=3)
        self.assertIsNone(r1["place"])
        self.assertTrue(any("not in the field" in w for w in r1["warnings"]))
        self.assertTrue(any("over the 6" in w for w in r1["warnings"]))
        self.assertEqual(out["2"]["double_with_next"], [], "the last race has no double")


class TestCredentials(unittest.TestCase):
    def test_key_from_dotenv_and_placeholder_ignored(self):
        from llm_picks.batch import client_from_env
        saved = {k: os.environ.pop(k) for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") if k in os.environ}
        d = tempfile.mkdtemp()
        try:
            with open(os.path.join(d, ".env"), "w") as fh:
                fh.write("ANTHROPIC_API_KEY=sk-test-123\n")
            self.assertEqual(client_from_env(d).api_key, "sk-test-123")
            with open(os.path.join(d, ".env"), "w") as fh:
                fh.write("ANTHROPIC_API_KEY=your-anthropic-key-here\n")
            self.assertIsNone(client_from_env(d).api_key, "the .env.example placeholder is not a key")
        finally:
            shutil.rmtree(d, ignore_errors=True); os.environ.update(saved)


class TestBatchAndScoring(unittest.TestCase):
    def setUp(self):
        from ui.server import Desk
        self.tmp = tempfile.mkdtemp(prefix="racedesk-llm-")
        shutil.copy(os.path.join(ROOT, "rules_config.json"), os.path.join(self.tmp, "rules_config.json"))
        os.makedirs(os.path.join(self.tmp, "data", "out")); os.makedirs(os.path.join(self.tmp, "results"))
        with open(os.path.join(self.tmp, "data", "out", "dmr1106y.card.json"), "w", encoding="utf-8") as fh:
            json.dump(build_card(), fh)
        self.desk = Desk(self.tmp)
        self.desk.run("dmr1106y")
        self.out = os.path.join(self.tmp, "data", "out")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_submit_collect_and_score(self):
        import llm_picks.batch as B
        client = FakeClient()
        r = B.submit(self.tmp, B.cards_of_date(self.tmp, "2026-11-06"), {"llm": {"effort": "high"}}, client=client)
        self.assertEqual(r["submitted"], ["dmr1106y"]); self.assertEqual(r["batch_id"], "msgbatch_1")
        req = client.messages.batches.created[0][0]
        self.assertEqual(req["custom_id"], "dmr1106y")
        params = req["params"]
        self.assertEqual(params["model"], "claude-opus-5-5")
        self.assertEqual(params["output_config"]["effort"], "high")
        self.assertEqual(params["output_config"]["format"]["type"], "json_schema")
        self.assertNotIn("tools", params, "no web search or any other tool")
        self.assertNotIn("thinking", params)
        rec = load_record(self.out, "dmr1106y")
        self.assertEqual(rec["status"], "submitted"); self.assertFalse(rec["results_on_file_at_submit"])
        self.assertEqual(len(rec["input_sha256"]), 64); self.assertNotIn("input_text", rec)
        self.assertEqual(B.submit(self.tmp, ["dmr1106y"], None, client=client)["skipped"], {"dmr1106y": "already submitted"})

        got = B.collect(self.tmp, client=client)
        self.assertEqual(got["done"], ["dmr1106y"])
        rec = load_record(self.out, "dmr1106y")
        self.assertEqual(rec["status"], "done"); self.assertEqual(rec["usage"], {"input_tokens": 12000, "output_tokens": 3000})
        r1 = rec["races"]["1"]
        self.assertEqual(r1["win"], rec["fields"]["1"][0]); self.assertAlmostEqual(sum(r1["probs"].values()), 1.0, places=3)

        # the results: #1 wins race 1 (the LLM's win pick), the payoffs for the comparison
        with open(os.path.join(self.tmp, "results", "dmr1106y.results.json"), "w", encoding="utf-8") as fh:
            json.dump({"track": "Del Mar", "date": "2026-11-06", "races": [
                {"race_no": 1, "finish": ["1", "2", "3"], "win": 5.0, "place": {"1": 3.0, "2": 2.6}, "show": {"1": 2.4, "2": 2.2, "3": 2.8},
                 "source": "chart", "exotics": [{"type": "EXACTA", "base": 2.0, "combo": "1/2", "payout": 20.0},
                                                {"type": "TRIFECTA", "base": 0.5, "combo": "1/2/3", "payout": 30.0}]},
                {"race_no": 2, "finish": ["2", "1", "3"], "win": 7.0, "source": "chart", "exotics": [{"type": "DOUBLE", "base": 1.0, "combo": "1/2", "payout": 15.0}]}]}, fh)
        from handicapper.results import backtest, load_results
        from handicapper.snapshot import pre_race_by_race
        res = load_results(os.path.join(self.tmp, "results", "dmr1106y.results.json"))
        snap = pre_race_by_race(self.out, "dmr1106y", res)
        self.assertEqual(snap["races"][0]["llm"]["win"], "1")
        s = backtest(snap, res)["summary"]
        self.assertEqual((s["llm_races"], s["llm_pick_wins"]), (2, 1))
        from handicapper.sources import compare
        c = compare(self.tmp, json.load(open(os.path.join(self.tmp, "rules_config.json"))))["sources"]["llm"]
        self.assertEqual(c["races"], 2)
        self.assertEqual((c["by_type"]["WIN"]["won"], c["by_type"]["EXACTA"]["won"], c["by_type"]["TRIFECTA"]["won"]), (1, 1, 1))
        self.assertEqual((c["by_type"]["DOUBLE"]["won"], c["by_type"]["DOUBLE"]["ret"]), (1, 15.0), "#1 then #2: the ticket's 1 / 1,2 pays the $1 double")
        from handicapper import evaluation as EV
        recs = EV.race_records(self.tmp, json.load(open(os.path.join(self.tmp, "rules_config.json"))))
        self.assertTrue(all(r["has_llm"] for r in recs))
        self.assertEqual(EV.data_watch(recs)["gates"]["llm_value"]["have"], 2)
        pl = self.desk.payload("dmr1106y")
        self.assertEqual(pl["llm"]["status"], "done"); self.assertEqual(pl["picks"]["races"][0]["llm"]["win"], "1")

    def test_refusal_pending_and_bad_picks(self):
        import llm_picks.batch as B
        client = FakeClient(ended=False)
        B.submit(self.tmp, ["dmr1106y"], None, client=client)
        got = B.collect(self.tmp, client=client)
        self.assertEqual(got["pending"]["msgbatch_1"]["cards"], ["dmr1106y"])
        self.assertEqual(load_record(self.out, "dmr1106y")["status"], "submitted")
        client = FakeClient(stop_reason="refusal")
        B.submit(self.tmp, ["dmr1106y"], None, client=client, force=True)
        got = B.collect(self.tmp, client=client)
        self.assertIn("refusal", got["errors"]["dmr1106y"])
        self.assertEqual(load_record(self.out, "dmr1106y")["status"], "error")
        client = FakeClient(bad_pick=True)
        B.submit(self.tmp, ["dmr1106y"], None, client=client)        # an error can be sent again without force
        B.collect(self.tmp, client=client)
        r1 = load_record(self.out, "dmr1106y")["races"]["1"]
        self.assertIsNone(r1["win"]); self.assertTrue(any("win pick #99" in w for w in r1["warnings"]))


if __name__ == "__main__":
    unittest.main()
