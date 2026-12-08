# Checking the nutrient model: rules written before the run

[Project overview](../README.md) · [Model](model.md) · [First validation](validation.md) · [Plan](plans/liquid-handling.md)

**Written 2026-12-08, before any nutrient-model run against this data, and committed on its own** so git shows the order. The [first validation](validation.md) set its rules and results in one commit, and its pass rule turned out too weak to tell a real model from a constant growth rate. This page fixes the rules and a null baseline first.

## The data

Pinto et al. 2026, *Marine Drugs* 24:124, doi:[10.3390/md24040124](https://doi.org/10.3390/md24040124), CC BY 4.0. These are the same 12 runs as the first validation, so **this is not an independent dataset**; the light path (5 cm) was chosen while fixing a failure on it. What's new is the nitrogen axis:

- Medium: modified OECD medium. **Phosphorus was not varied** (about 10 mg P/L, from 45 mg KH₂PO₄/L). **Nitrate was varied** (NaNO₃) to set the molar N:P ratio. So N is about 4.5 mg N/L per unit of N:P: about 8.6 mg N/L at 1.9 (the paper measured 10.3 for E9), about 41 at 9, and about 193 at 42.6.
- Nutrient removal by day 14, at N:P 9 (E1, E2, E11, E12): nitrate 96.9–97.9 %, phosphate 99.9–100.2 % (the paper's Table 2).
- Biomass at day 14: E9 (N:P 1.9) 875 mg/L, E10 (N:P 42.6) 840 mg/L, so the 22-fold N range made little difference.
- The inoculum was grown in nutrient-replete OECD medium. Washing isn't stated, so the model assumes cells start at their maximum quotas and carry no medium over. That's an assumption, and the result will say how sensitive it is.

## The rules

- **No fitting.** Droop parameters come from the literature, recorded with sources in `docs/model.md`, and are fixed before the first run. Conditions are the paper's: each run's temperature, its starting biomass, its nitrate (from its N:P ratio), 10 mg P/L, 55 µmol/m²/s, pH 7.25, and the 5 cm light path.
- **Measure A, nitrate removal.** At N:P 9, the model's nitrate removed by day 14 must be between **90 % and 100 %** in all four centre-point runs (measured 96.9–97.9 %).
- **Measure B, phosphate removal.** At N:P 9, the model's phosphate removed by day 14 must be **at least 90 %** in all four runs (measured about 100 %).
- **Measure C, the nitrogen response.** The model's day-14 biomass ratio E9 ÷ E10 (low N ÷ high N) must be between **0.89 and 1.20**: within ±15 % of the measured 1.04. Low nitrogen must not wreck growth that the data shows was fine.
- **Measure D, do no harm.** The first validation's early-growth test (model within ±30 % of the measured days 0–4 rate) must pass at least as many runs as without nutrients (9 of 12).

## The null baseline, and what can pass without biology

The **null model** is today's model with nutrients off.
- It can't produce A or B at all: it has no nutrients to remove.
- It passes C trivially, since it has no N response (its ratio comes only from temperature and starting biomass). C is a do-no-harm check, not evidence for the nitrogen model.
- D is a do-no-harm check by construction.

So **A and B are the only measures that test something new.** Even they test bookkeeping more than biology: a model that takes up everything quickly passes. The write-up will say so, and won't claim the nitrogen model is validated by a pass.

## Results (run 2026-12-08, after the rules and parameters were committed)

Run with `uv run python -m algae_sim.validation_nutrients`.

| Measure | Rule | Result | Verdict |
|---|---|---|---|
| A, nitrate removed by day 14 at N:P 9 | 90–100 % | 100 % in all four runs (measured 96.9–97.9 %) | **Pass** |
| B, phosphate removed at N:P 9 | ≥ 90 % | 100 % in all four runs | **Pass** |
| C, day-14 biomass E9 ÷ E10 (low N ÷ high N) | 0.89–1.20 | **0.66** (measured 1.04; null model 1.00) | **Fail** |
| D, early growth within ±30 % | ≥ 9 of 12 | 10 of 12 (null 9) | **Pass** |

**What the passes mean.** Little. A and B only show the model can empty a flask; any fast uptake would pass. D shows no harm. Unprompted, the model also reproduces the paper's qualitative statement that "higher N concentrations lower the NO3-N removal efficiency": 72.5 % and 95.3 % removed at N:P 27, 56.8 % at 42.6. That wasn't a pre-registered measure.

**What the failure means.** The data show the nitrogen range from 8.8 to 197 mg N/L barely mattered (E9 875 mg/L, E10 840 mg/L at day 14). The model gets both ends wrong:
- **Low N ends too low (0.72 g/L).** The quota approaches Q_min and growth slows.
- **High N ends too high (1.09 g/L, against 0.84 measured).** Switching nutrients on also switches off the logistic cap. At 0.8 g/L that cap had been slowing growth by about a third, so it was doing real work beyond standing in for nitrogen.

**Diagnostics** (after the result, not part of the test):

| Variant | E9 | E10 | Ratio |
|---|---|---|---|
| As registered (Q_min,N 0.03) | 0.72 | 1.09 | 0.66 |
| Q_min,N 0.017 (Wágner, 1 L) | 0.88 | 1.09 | 0.81 |
| Q_min,N 0.013 (Wágner, 24 L) | 0.94 | 1.09 | 0.86 |
| Q_max,N 0.18 (Wágner, 24 L) | 0.80 | 1.09 | 0.73 |
| Inoculum N quota 0.08 (partly starved) | 0.59 | 1.09 | 0.54 |

**No published nitrogen value makes C pass,** because the high-N run overgrows whatever the low-N run does. Something other than nitrogen capped these cultures near 0.85 g/L.
- **Candidate, a hypothesis not tested:** carbon supply. Pinto aerated with plain air and added no CO₂, and the model has no carbon limitation (its pH/CO₂ model assumes CO₂ dosing).
- **Other candidates:** light at 55 µmol/m²/s through a light path the paper doesn't report, and storage carbon (N-starved *Chlorella* keeps adding dry weight as starch and lipid, which a single-quota Droop model doesn't represent).

## What this means for the plan

- **The nutrient model stays off by default and is not called validated.** It passes the bookkeeping measures and fails the one about biology.
- **The microplate screen can't treat nitrogen as the only limit.** Wells have no CO₂ dosing either, so carbon supply needs modelling, or a declared assumption, before a plate screen says anything about nitrate. Fable's review raised the same point; this result makes it concrete.
- **Followed up:** option (1) was built and checked in [validation-carbon.md](validation-carbon.md); carbon supply does not explain the cap on its own.
- **Options:** (1) add inorganic-carbon supply limitation (gas transfer from air), checked against the same runs with a rule written first; or (2) keep nutrients as a teaching feature and build the plate screen with explicitly illustrative biology. Steven's call.
