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

## Results

Not yet run.
