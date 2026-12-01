"""Gate reviews: the conditional-logit fitter recovers known coefficients, the engine's blend is reproduced exactly,
the validation splits never score a race with a fit that saw it, and a verdict needs the whole interval."""
from __future__ import annotations

import math
import os
import sys
import unittest

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from handicapper import gate_reviews as G                     # noqa: E402
from handicapper.probability import race_probs                # noqa: E402


def synthetic(n_races: int, seed: int = 1, a: float = 0.4, b: float = 0.8) -> list[dict]:
    rnd = np.random.default_rng(seed)
    rows = []
    for i in range(n_races):
        k = int(rnd.integers(5, 11))
        score = rnd.normal(40, 10, k)
        q = rnd.dirichlet(np.ones(k) * 2)
        ml = list(np.round(1.0 / q - 1.0, 2))
        r = {"card": f"c{i // 9:03d}y", "date": f"2026-11-{1 + i // 40:02d}", "race_no": i % 9 + 1, "pgm": [str(j + 1) for j in range(k)],
             "score": list(score), "elim": [False] * k, "ml": ml, "printed": [0.0] * k}
        u = a * score / 10.0 + b * np.log(G.ml_probs(r))
        p = np.exp(u - u.max()); p /= p.sum()
        r["winners"] = [r["pgm"][int(rnd.choice(k, p=p))]]
        rows.append(r)
    return rows


class TestFit(unittest.TestCase):
    def test_recovers_coefficients(self):
        rows = synthetic(3000)
        b = G.fit_logit(rows, ("score", "log_ml"))
        self.assertAlmostEqual(b[0], 0.4, delta=0.08)
        self.assertAlmostEqual(b[1], 0.8, delta=0.12)

    def test_blend_matches_the_engine(self):
        r = synthetic(1)[0]
        r["elim"][0] = True
        live = [{"pgm": p, "score": s, "ml_decimal": m} for p, s, m, e in zip(r["pgm"], r["score"], r["ml"], r["elim"]) if not e]
        want = race_probs(live, {"logit_scale": 18.0, "ml_blend": 0.35})["win"]
        got = G.blend_probs(r, 18.0, 0.35)
        self.assertEqual(got[0], 0.0, "an eliminated horse has probability 0 in the engine")
        for p, g in zip(r["pgm"][1:], got[1:]):
            self.assertAlmostEqual(want[p], g, places=3)
        g2 = G.blend_probs(r, 18.0, 0.35, 0.05)
        self.assertAlmostEqual(g2[0], 0.05); self.assertAlmostEqual(float(g2.sum()), 1.0, places=6)

    def test_log_loss_and_dead_heat(self):
        r = {"pgm": ["1", "2", "3"], "winners": ["1", "2"]}
        self.assertAlmostEqual(G.race_log_loss([0.5, 0.3, 0.2], r), -math.log(0.8))
        self.assertAlmostEqual(G.race_log_loss([0.0, 1.0, 0.0], {"pgm": ["1", "2", "3"], "winners": ["1"]}), -math.log(0.001 / 1.002), places=6)


class TestSplitsAndVerdicts(unittest.TestCase):
    def test_forward_blocks_train_only_on_earlier_dates(self):
        rows = synthetic(400)
        for train, test in G.forward_blocks(rows):
            self.assertTrue(train and test)
            self.assertLess(max(r["date"] for r in train), min(r["date"] for r in test))

    def test_card_folds_keep_cards_together(self):
        rows = synthetic(200)
        seen = set()
        for train, test in G.card_folds(rows, 5, 3):
            self.assertFalse({r["card"] for r in train} & {r["card"] for r in test})
            seen |= {(r["card"], r["race_no"]) for r in test}
        self.assertEqual(len(seen), len({(r["card"], r["race_no"]) for r in rows}))

    def test_verdict_needs_the_whole_interval(self):
        self.assertEqual(G.verdict({"mean": -0.02, "ci95": [-0.04, -0.001]}), "**better**")
        self.assertEqual(G.verdict({"mean": -0.02, "ci95": [-0.04, 0.001]}), "no measurable difference")
        self.assertEqual(G.verdict({"mean": 0.02, "ci95": [0.001, 0.04]}), "worse")
        ci = G.paired_ci([1.0, 2.0, 3.0], [1.5, 2.5, 3.5])
        self.assertEqual(ci["mean"], -0.5); self.assertEqual(ci["ci95"], [-0.5, -0.5])


if __name__ == "__main__":
    unittest.main()
