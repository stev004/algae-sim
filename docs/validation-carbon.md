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

## Results

Not yet run.
