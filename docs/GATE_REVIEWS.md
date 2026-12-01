# Gate reviews: 519 races on 54 cards (2026-11-07 to 2026-11-29)

Read-only reviews for the gates the data watch reports met (`GATE_MET_AWAITING_OWNER_REVIEW`). Nothing here changes `rules_config.json` or any rule; every proposal below is the owner's decision. Method: `handicapper/gate_reviews.py` (docstring). Score: log loss per race (lower is better; the floor 0.001 as in the evaluation). A difference is per race, paired, with a bootstrap 95% interval; a candidate counts as better only when the whole interval is below zero.

## 1. Calibration (gate `global_calibration`)

519 races; 292 predicted out of sample by forward chaining (each block of dates by a candidate chosen or fitted on every earlier date only).

| Candidate | Held-out log loss | Difference with the engine as printed | Verdict |
|---|---|---|---|
| Engine as printed (scale 18, ML weight 0.35, eliminated = 0) | 2.0262 |  |  |
| Morning line alone | 1.8567 | -0.1696 [-0.2910, -0.0601] | **better** |
| Engine model alone, scale 18 (value V1, fair odds, minimum price) | 2.1103 | +0.0841 [+0.0526, +0.1177] | worse |
| Engine model alone, scale and eliminated share chosen on earlier dates | 1.8951 | -0.1312 [-0.2331, -0.0404] | **better** |
| Linear blend, scale and ML weight chosen on earlier dates | 2.0044 | -0.0218 [-0.0477, +0.0052] | no measurable difference |
| Linear blend + a probability for eliminated horses, chosen on earlier dates | 1.8516 | -0.1746 [-0.2741, -0.0844] | **better** |
| Conditional logit: morning line + eliminated (no ability score) | 1.8684 | -0.1579 [-0.2642, -0.0615] | **better** |
| Conditional logit: ability score + morning line + eliminated | 1.8448 | -0.1814 [-0.2824, -0.0926] | **better** |
| Every horse equal (1 / field) | 2.0685 |  |  |

Chosen on the earlier dates, per block: 2026-11-19..2026-11-21: blend scale 18, ML weight 0.7, eliminated 0.03; model alone scale 32; 2026-11-22..2026-11-26: blend scale 18, ML weight 0.7, eliminated 0.05; model alone scale 32; 2026-11-27..2026-11-29: blend scale 20, ML weight 0.7, eliminated 0.05; model alone scale 32.

Against the morning line alone: the engine as printed +0.1696 [+0.0601, +0.2910] (worse); the blend with eliminated horses -0.0050 [-0.0353, +0.0275] (no measurable difference); the conditional logit -0.0118 [-0.0403, +0.0166] (no measurable difference).

Does the ability score add to the morning line? Logit with the score against the logit without it: forward chaining -0.0235 [-0.0475, -0.0002] (**better**); five card folds x 10 over all 519 races -0.0205 [-0.0375, -0.0013] (**better**).

Eliminated horses: 314 ran, 18 won; their morning lines expected 21.5. The engine gives each of them probability 0, so every eliminated winner costs the floor (6.9 in log loss).

Fitted on every race (for the proposal, not validated on itself): blend scale 18, ML weight 0.7, eliminated share 0.05; model alone scale 32, eliminated share 0.05; logit {'score': 0.168, 'log_ml': 0.762, 'elim': -0.047} (score per 10 points).

### Reliability (live horses, every race)

| Predicted | Engine model alone (scale 18): horses, predicted, won | Engine as printed | Morning line |
|---|---|---|---|
| 0.00-0.05 | 1308, 0.032, 0.047 | 827, 0.036, 0.028 | 612, 0.038, 0.033 |
| 0.05-0.10 | 1024, 0.071, 0.114 | 1262, 0.072, 0.095 | 1109, 0.074, 0.071 |
| 0.10-0.20 | 753, 0.142, 0.157 | 1018, 0.142, 0.148 | 1452, 0.145, 0.140 |
| 0.20-0.30 | 297, 0.243, 0.192 | 340, 0.241, 0.215 | 494, 0.241, 0.263 |
| 0.30-0.40 | 159, 0.345, 0.258 | 179, 0.343, 0.291 | 142, 0.331, 0.380 |
| 0.40-0.60 | 205, 0.492, 0.312 | 179, 0.476, 0.341 | 31, 0.452, 0.484 |
| 0.60-1.00 | 96, 0.737, 0.458 | 37, 0.684, 0.622 | 2, 0.688, 0.500 |

## 2. Timeform's incremental value (gate `timeform_value`)

233 races on 24 cards (2026-11-18 to 2026-11-29), five card folds repeated ten times. Base: the conditional logit on the ability score, the morning line and elimination (held-out log loss 1.8185; the engine as printed on the same races 1.9864).

| Added to the base | Held-out log loss | Difference with the base | Verdict | Dirt | Turf |
|---|---|---|---|---|---|
| + Timeform figures | 1.8184 | -0.0000 [-0.0161, +0.0162] | no measurable difference | +0.0066 [-0.0143, +0.0278] (136) | -0.0153 [-0.0434, +0.0170] (58) |
| + Timeform pace (early, late) | 1.8104 | -0.0081 [-0.0338, +0.0160] | no measurable difference | -0.0037 [-0.0335, +0.0268] (136) | -0.0426 [-0.0890, +0.0072] (58) |
| + Timeform Top Fig #1, Power Pick #1 | 1.8256 | +0.0072 [+0.0003, +0.0141] | worse | +0.0101 [+0.0016, +0.0187] (136) | -0.0020 [-0.0166, +0.0127] (58) |
| + all Timeform | 1.8228 | +0.0043 [-0.0218, +0.0298] | no measurable difference | +0.0140 [-0.0173, +0.0452] (136) | -0.0341 [-0.0817, +0.0195] (58) |
| + Brisnet Prime Power (for scale) | 1.8226 | +0.0041 [+0.0001, +0.0088] | worse | +0.0033 [-0.0018, +0.0084] (136) | +0.0014 [-0.0045, +0.0075] (58) |

Coefficients fitted on every race: + Timeform figures: {'score': 0.179, 'log_ml': 0.655, 'elim': 0.211, 'tf_top_z': 0.147, 'tf_missing': 0.316}; + Timeform pace (early, late): {'score': 0.174, 'log_ml': 0.625, 'elim': 0.278, 'tf_early_z': 0.344, 'tf_late_z': 0.276, 'tf_missing': 0.354}; + Timeform Top Fig #1, Power Pick #1: {'score': 0.179, 'log_ml': 0.7, 'elim': 0.179, 'tf_rank1': 0.046, 'tf_power1': 0.132}; + all Timeform: {'score': 0.169, 'log_ml': 0.603, 'elim': 0.268, 'tf_top_z': 0.091, 'tf_early_z': 0.314, 'tf_late_z': 0.249, 'tf_missing': 0.335, 'tf_rank1': -0.1, 'tf_power1': -0.007}; + Brisnet Prime Power (for scale): {'score': 0.175, 'log_ml': 0.715, 'elim': 0.189, 'prime_power_z': 0.045}.

| Pick | Races | Engine top pick won | Their pick won | Agreed (won) | Disagreed: engine won / they won |
|---|---|---|---|---|---|
| Top Fig #1 | 198 | 59 | 47 | 69 (24) | 129: 35 / 23 |
| Power Pick #1 | 220 | 66 | 62 | 99 (36) | 121: 30 / 26 |

## 3. Racing Dudes' incremental value (gate `racing_dudes_value`)

235 races on 24 cards (2026-11-20 to 2026-11-29), five card folds repeated ten times. Base: the conditional logit on the ability score, the morning line and elimination (held-out log loss 1.8195; the engine as printed on the same races 1.9606).

| Added to the base | Held-out log loss | Difference with the base | Verdict | Dirt | Turf |
|---|---|---|---|---|---|
| + Racing Dudes Win pick | 1.8218 | +0.0023 [-0.0047, +0.0096] | no measurable difference | +0.0015 [-0.0077, +0.0117] (133) | -0.0075 [-0.0180, +0.0041] (67) |
| + Racing Dudes top four | 1.8193 | -0.0002 [-0.0171, +0.0168] | no measurable difference | +0.0080 [-0.0156, +0.0320] (133) | -0.0233 [-0.0537, +0.0091] (67) |

Coefficients fitted on every race: + Racing Dudes Win pick: {'score': 0.169, 'log_ml': 0.918, 'elim': 0.073, 'rd_win': -0.145}; + Racing Dudes top four: {'score': 0.156, 'log_ml': 0.773, 'elim': 0.048, 'rd_win': -0.154, 'rd_top4': 0.346}.

| Pick | Races | Engine top pick won | Their pick won | Agreed (won) | Disagreed: engine won / they won |
|---|---|---|---|---|---|
| Win pick | 222 | 66 | 58 | 119 (37) | 103: 29 / 21 |

## What is the owner's to decide

Each item is a proposal from the measurements above; the code changes nothing until the owner says so.

1. **A probability for eliminated horses** instead of 0 (about 0.05 each). They won 18 of 314 starts against 21.5 expected from their morning lines. Picks stay as they are: an eliminated horse is still never picked; only the probability (and what is priced from it) changes. With the blend refit: -0.1746 [-0.2741, -0.0844] (**better**); the refit without it: -0.0218 [-0.0477, +0.0052] (no measurable difference).
2. **Morning-line weight 0.35 -> 0.7**, scale 18. Together with 1, the printed probability is as good as the morning line (-0.0050 [-0.0353, +0.0275]).
3. **The model alone (value V1, fair odds, minimum price): scale 18.0 -> 32** with the eliminated share: -0.2152 [-0.3190, -0.1189] (**better**). At scale 18 it is overconfident: horses it rates 40-60% won 31%, so more horses look like value than are. Expect fewer value bets.
4. **Conditional logit** (`ConditionalLogitRaceModel`): the best held-out score (1.8448), and the ability score adds information to the morning line (-0.0205 [-0.0375, -0.0013], **better**); against the morning line alone it is no measurable difference yet (-0.0118 [-0.0403, +0.0166]). A code change: proposed for a later review with more races.
5. **Timeform**: no feature set is measurably better than the base overall. Pace on turf: -0.0426 [-0.0890, +0.0072] over 58 turf races. No rule should read Timeform now; whether to keep buying it is a cost question for the owner. If kept, re-test turf pace at about 150 turf races.
6. **Racing Dudes**: their ranking adds nothing measurable to the engine's (-0.0002 [-0.0171, +0.0168]). Keep it as a benchmark. Their betting edge so far was in ticket structure (wider doubles), not in picking winners - a separate question.
