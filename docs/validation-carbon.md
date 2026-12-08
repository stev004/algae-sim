# Checking carbon supply: rules written before the run

[Project overview](../README.md) · [Model](model.md) · [Nutrient check](validation-nutrients.md) · [First validation](validation.md)

**Written 2026-12-08, before any carbon-supply model existed or ran, and committed on its own** so git shows the order. Next come the parameters with sources (their own commit), then the code, then one run.

## The question

The [nutrient check](validation-nutrients.md) failed its nitrogen-response measure C: model day-14 biomass E9 ÷ E10 (low N ÷ high N) was 0.66 against a measured 1.04. The high-N run E10 overgrew (model 1.09 g/L, measured 0.84) once the logistic cap was switched off. Something other than nitrogen capped those cultures near 0.85 g/L.

**Hypothesis under test:** inorganic-carbon supply. Pinto et al. 2026 (doi:[10.3390/md24040124](https://doi.org/10.3390/md24040124)) aerated with plain air at 1.0 vvm through a ring sparger, added no CO₂, and held pH at 7–7.5 (method not stated). With air only, CO₂ reaches the culture through gas-liquid transfer, which caps the volumetric rate of carbon fixation.

## Conditions, fixed now

Same as the nutrient check (each run's temperature and starting biomass, its nitrate from its N:P ratio, 10.24 mg P/L, 55 µmol/m²/s, the 5 cm light path, full inoculum quotas, the Droop parameters as committed), plus:

- **Gas:** air at 420 ppm CO₂ and 1 atm.
- **pH:** held at 7.25 throughout by an idealised titrant that adds no carbon. Pinto doesn't say how pH was controlled; a CO₂-based controller is ruled out by "no added CO₂".
- **Medium carbon:** Pinto's modified OECD medium contains 500 mg/L NaHCO₃, so the run starts with 5.95 mM dissolved inorganic carbon. At pH 7.25 that is far above air equilibrium and mostly degasses within hours, apart from what the cells fix first.
- **kLa:** one central value for Pinto's vessel, chosen from the literature and committed with the parameters before the run. Pinto doesn't report kLa. The literature range is also committed now, but the sensitivity across it is a diagnostic reported after the result, never a way to pick a passing value.
- **No fitting.** Every carbon parameter comes from the literature with a source, recorded in `docs/model.md`.

## The rules

The model under test is the nutrient model plus carbon supply. Its **null** is the nutrient model as registered (carbon supply off). The original model (no nutrients, no carbon supply, logistic cap on) is reported for context.

- **Measure C, the nitrogen response (repeated).** Day-14 biomass E9 ÷ E10 must be between **0.89 and 1.20** (within ±15 % of the measured 1.04). Null: 0.66, fail.
- **Measure E, the cap itself.** E10's day-14 biomass must be within **±15 % of the measured 0.84 g/L**, so **0.714–0.966 g/L**. Null: 1.09 g/L, fail.
- **Measure D, do no harm to early growth.** The first validation's test (model days 0–4 rate within ±30 % of measured) must pass in **at least 10 of 12 runs**, the nutrient model's count (the original model passes 9).
- **Measure F, do no harm late.** At least as many runs as the nutrient model must have day-14 biomass within **±20 %** of measured: **at least 6 of 12** (the original model has 7).

**Verdict on the hypothesis, decided now:**
- Carbon supply is called a *plausible* explanation of the cap only if **C and E both pass and D and F hold**. Even then it is not validated: the same 12 runs, one uncertain vessel parameter.
- If C or E fails at the committed kLa, carbon supply as modelled **does not explain the cap**. The kLa sweep can then only say whether some value inside the literature range would; with one free parameter and two targets, that is weak evidence and will be labelled as such.

## What can pass without the hypothesis being right

- **A constant extra limit would also pass E.** Any factor that slows dense cultures (light, a tuned logistic) can bring E10 down. E tests the size of the effect, not the mechanism.
- **C can pass by dragging both runs down together** rather than by explaining why low N was harmless. The result will say which limit binds in E9 and E10 over days 7–14.
- **Transfer-limited supply grows linearly, not towards a plateau.** At a fixed kLa the maximum carbon supply is constant, so a carbon-limited culture keeps adding the same mass per day. If the data's slowdown is a true plateau, carbon supply can't produce it on its own; the per-interval growth will be reported against the measured days 4–7 and 7–14.
- **Same data as before.** This is the third check on Pinto's 12 runs, and the light path was set while fixing a failure on them. None of this is independent validation.

## Results (run 2026-12-08, after the rules, parameters and code were committed)

Run with `uv run python -m algae_sim.validation_carbon` (about 2 minutes). kLa(CO₂) 9 /h, air at 420 ppm, 5.95 mM medium DIC, pH 7.25 by titrant.

| Measure | Rule | Result | Null (nutrient model) | Verdict |
|---|---|---|---|---|
| C, day-14 E9 ÷ E10 | 0.89–1.20 | **0.76** (E9 0.70, E10 0.92; measured 1.04) | 0.66 | **Fail** |
| E, E10 day-14 biomass | 0.714–0.966 g/L | 0.918 g/L (measured 0.84) | 1.088 | Pass |
| D, early growth within ±30 % | ≥ 10 of 12 | 11 of 12 | 10 | Pass |
| F, day-14 within ±20 % | ≥ 6 of 12 | 7 of 12 | 6 | Pass |

**By the rule written in advance, carbon supply as modelled does not explain the cap: C fails.** It moves both measures the right way. E10 drops from 1.09 to 0.92 g/L and E passes, near its upper edge. But the low-N run E9 stays at 0.70 g/L (measured 0.88), because its limit is nitrogen in the model, and carbon doesn't touch that.

**Diagnostics** (after the result, not part of the test):

*The curve has the wrong shape.* E10 growth per interval, mg/L/day:

| Days | 0–4 | 4–7 | 7–14 |
|---|---|---|---|
| Measured | 94 | 62 | 12 |
| Nutrient + carbon model | 65 | 57 | 42 |
| Nutrient model (null) | 130 | 67 | 25 |

Transfer-limited supply makes growth nearly linear, as the pre-registration warned. The data decelerate to almost nothing by days 7–14. The carbon model is too slow early and over three times too fast late. It passes E by ending in the right place, not by tracking the curve.

*Most of the E10 effect comes from K, not from transfer.* The Monod K of 6.4 µM caps growth at 0.69 of maximum even at air saturation (14 µM CO₂). Over days 7–14, growth in the 25 °C runs reaches only 0.84–0.94 of what light alone would allow. The K sweep shows the cap's size is set mostly by K:

| Variant | C | E9 | E10 | D | F |
|---|---|---|---|---|---|
| As registered (kLa 9 /h, K 6.4 µM) | 0.76 | 0.70 | 0.92 | 11 | 7 |
| kLa 4.5 /h (literature low end) | 0.97 | – | 0.67 | 1 | 3 |
| kLa 18 /h (literature high end) | 0.69 | – | 1.02 | 11 | 7 |
| K 1 µM (transfer alone limits) | 0.69 | 0.72 | 1.03 | 11 | 7 |
| K 20 µM | 0.85 | 0.61 | 0.73 | 3 | 4 |
| Q_min,N 0.017 (Wágner, 1 L), with carbon | 0.89 | 0.82 | 0.92 | 11 | 8 |
| Q_min,N 0.017, no carbon | 0.81 | 0.88 | 1.09 | 9 | 6 |

- **No kLa in the literature range passes everything.** At 4.5 /h C passes (0.97), but only by starving every run: early growth fails in 11 of 12.
- **The one combination that clears every bar is two post-hoc choices** (the Wágner Q_min,N plus carbon at the registered kLa), and it clears C by 0.002 (0.892 against 0.89). Two parameters, chosen after seeing the failures, against two targets: no evidence. It is recorded only so nobody rediscovers it and calls it a result.

## What this means

- **Carbon supply stays off by default and is not called validated.** It's a working, conserved, cited mechanism with an uncertain vessel parameter, useful for teaching and for the plate screen, where wells really do have no CO₂ supply.
- **Carbon isn't what capped Pinto's cultures, or isn't all of it.** It can lower the high-N endpoint, but it can't produce the measured plateau, and it can't fix the low-N run.
- **What's left, roughly in order of suspicion:**
  1. *Growth after nitrogen runs out.* N-starved *Chlorella* keeps adding dry weight as starch and lipid; a single-quota Droop model stops instead. That is the E9 half of C.
  2. *Light.* At 55 µmol/m²/s a dense culture is strongly light-limited, and the light path, vessel geometry and photoacclimation are unknown. A longer effective path would slow late growth in every run, which is the shape the data have.
  3. *Losses that grow with density or age* (respiration in the dark interior, cell death), which the constant 0.007 /h maintenance doesn't represent.
  4. *How pH was held.* Unknown; CO₂-based control would make carbon irrelevant, base dosing with bicarbonate would change the supply.
- **For the plate screen:** wells need carbon supply, but with a measured or carefully argued surface kLa, and with pH computed from DIC and alkalinity rather than held by a titrant. That's the first thing to build there.
