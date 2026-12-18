# Plan: a microplate medium screen with a simulated liquid handler

[Project overview](../../README.md) · [Architecture](../architecture.md) · [Progress](../progress.md)

**Status: agreed 2026-12-08** (Steven, on condition of an independent review; Fable reviewed it the same day and agreed with nine changes, folded in below and listed at the end).

**Progress (2026-12-18):** slices 1 to 3 are merged (#3, #4, #5). Slice 4 is built on branch `plate-screen` ([result below](#slice-4-result-2026-12-18)); AutoLab is repinned to `0d11840`. Carbon supply is on branch `carbon-supply` (no PR yet). The dashboard (slice 5) stays deferred.

## The idea in one paragraph

A liquid-handling robot mixes different nitrate and phosphate levels into a 96-well plate and inoculates every well with algae. The plate sits in an incubator; a plate reader reads OD750 every few hours. AutoLab proposes medium recipes, the robot builds them, and the results come back as evidence. Everything is simulated: the robot by [PyLabRobot](https://github.com/PyLabRobot/pylabrobot)'s simulator backend, the biology and the plate reader by algae-sim. It adds the skills a lab-automation role uses daily (deck layouts, tips, volumes, plate effects, two instruments working together) and fixes the growth model's biggest known gap: no nutrient limit.

## What I checked (2026-12-08)

- **PyLabRobot 0.2.2** (PyPI, July 2026; MIT; pure Python, two small dependencies) runs on Python 3.12. A spike in a scratch environment built a STARlet deck with a tip carrier and two plates, then pipetted 100 µL from one well to another. Volume and tip tracking worked, and the simulator raised the real robot's errors: `NoTipError` when aspirating without a tip, and `TooLittleLiquidError` from an empty well.
- **PyLabRobot 1.0.0b1** is a beta (September 2026), and 0.2.2 prints deprecation warnings for names it renames. **Pin 0.2.2 and use only the non-deprecated names**, so the move to 1.0 stays small.
- **Plate reader:** PyLabRobot's `PlateReader` takes a pluggable backend. Its "chatterbox" simulator returns fixed numbers, so we write our own backend that reads OD from the simulated culture in each well.
- **AutoLab fit:** the culture contract runs a controller with named reactors and controlled variables. QC only checks setpoint tracking for variables the device declares *tracked*. So **each well can be a "reactor"**, nitrate and phosphate can be untracked controlled variables (like light today), and replicates become wells. It looks workable, but the spike in slice 4 must confirm it before relying on it.

## Design: same rules as the reactor

| Reactor today | Plate screen |
|---|---|
| True state hidden in the simulator | True well contents (what the pipette *actually* delivered) hidden; PyLabRobot tracks what the robot *thinks* it delivered |
| Command vs applied | Commanded volume vs dispensed volume (pipetting error) |
| Sensors add noise, offset, dropout | Plate reader adds noise, saturation and edge-well drift |
| Local protection on the device | Robot-side checks: tip supply, liquid levels, plate already used |
| Standard-library core | The plate model and well truth stay standard-library in `algae_sim`; PyLabRobot lives only in a new optional `lab` extra (`algae_sim/lab/`) |

## Why the culture contract, not AutoLab's assay path

AutoLab already has an assay path: `domain/protocols.py` has dispense, aspirate, transfer, mix, incubate and absorbance commands, and `hardware/simulated/` has a liquid handler, incubator and spectrophotometer. Its culture contract says a culture is deliberately not an assay. Which contract the plate uses is **decided in writing after the AutoLab spike (slice 2)**, not assumed. Points against wells-as-reactors that the spike must settle:
- `apply_setpoints` is one serialised call per reactor, but a robot builds a whole plate at once;
- `reactor_groups()` assigns wells in order, so a randomised layout needs a logical-to-physical well map, redrawn per plate and recorded in evidence;
- nothing in the contract says "load a new plate";
- the QC check list is fixed and has no t = 0 read.

### Spike result (2026-12-08): the culture contract, with one AutoLab change

I read AutoLab's assay and culture paths (the AutoLab pinned at `176cebc`).

- **The assay path doesn't fit.** Its protocol compiler is written for one colorimetric assay (reagent volume, concentration, incubation time, one read at the end). Its devices are built in-process, with no plug-in point for outside devices. A growth screen needs readings over days, which that path doesn't do.
- **The culture path fits, unchanged, for:**
  - wells as reactors (any number);
  - nutrients as untracked controlled variables (QC checks setpoint tracking only for tracked ones);
  - parallel batches of any size;
  - plate building: `CultureRunner._apply_all` applies every replicate's setpoints and only then records `hold_started`, so the robot builds a group's wells first and the schedule starts after. In lockstep simulated time, building takes no device time; the robot's own time isn't modelled, which is a stated limit.
- **Needs an AutoLab change (required for slice 4):** `RESOURCE_METRICS` in `culture/models.py` is a fixed map (`energy` → `energy_kwh`, `co2` → `co2_g`). A nutrient-cost objective (nitrate and phosphate dosed, to minimise) needs AutoLab to accept resource metrics a controller declares. This goes to AutoLab's own session; algae-sim doesn't edit AutoLab.
- **Optional AutoLab changes:** a field for adapter-supplied layout metadata (the per-plate randomised well map) in evidence, and an inoculation (t = 0) reading. Until then the well map goes in the device's capture log, and inoculation checks are device fault codes.
- **Plate-level conditions:** temperature and light are shared by every well on a plate, so they are device settings, not controlled variables. The screen's factors are per-well: nitrate and phosphate (and inoculum density if needed).
- **Plate lifecycle:** a well is single-use. A command for a used well starts a new plate once every well of the current plate has finished. This is an adapter rule, recorded in the device's log.

## Slices (each one a PR with tests and a walkthrough)

1. **Nutrient-limited growth (core, standard library). Its own PR.**
   - Droop growth: uptake is Michaelis–Menten on external nitrate and phosphate, growth follows the cell's internal quota, and the scarcer nutrient limits (Liebig).
   - **Off by default.** With nutrients off, every existing output stays byte-identical. A regression test pins this, because the benchmark, validation and demo numbers all sit on `growth.py`.
   - **With nutrients on, the logistic cap (Xmax 2.3 g/L) is switched off.** It was documented as a stand-in for nutrient limits, so keeping it would count them twice. Self-shading and nutrients then set the ceiling.
   - **The inoculum is explicit:** its starting quotas, and the nutrients carried over with it, are parameters. Phosphorus luxury storage can hide P limitation in a single batch otherwise.
   - **Validation is written down before the run**, with a null baseline, given the lesson of `docs/validation.md`. It uses Pinto 2026's N:P runs first (E9 at N:P 1.9, E1/E2/E11/E12 at 9, E10 at 42.6, all at 25 °C). The paper is open access, so the OU proxy is needed only if that fails. These runs also informed the light-path calibration, so the docs will say it isn't independent.

2. **AutoLab spike (half a day, throwaway), then the plate as a simulated instrument (core).**
   - The spike decides culture contract vs assay path in writing (see above). Its answer shapes the plate API: plate lifecycle, well IDs, a t = 0 read.
   - `algae_sim/plate/` holds the true composition of every well and the biomass per well. One incubator sets temperature and light for the whole plate.
   - **Wells have no CO2 dosing.** In `carbon.py`, photosynthesis raises pH and growth stops at pH 9, so wells would stall on pH before nitrogen mattered. The medium is declared buffered at fixed pH. That assumption is stated, not hidden.
   - **The plate reader reads vertically through the well.** The path length comes from the liquid height: about 0.56 cm for 200 µL, against the 1 cm the 3.2 OD per g/L calibration assumes.
   - **Edge effects come through the biology.** Evaporation concentrates nutrients and cells and shortens the column; there's no bolted-on reader drift.
   - **Faults:** pipetting CV, a missed aspiration (air gap), a contaminated well. Pipetting error is the project's own illustrative model, labelled so: PyLabRobot's simulator only keeps the books, with no liquid classes.
   - Tests are deterministic and seeded.

3. **The robot (PyLabRobot, `lab` extra).** A deck layout with tip racks, a stock reservoir (nitrate, phosphate, base medium, inoculum) and the assay plate. A protocol compiles a recipe list into pipetting steps (tip use, mixing order, volumes). **Before anything moves**, it checks the tip budget and each source's volume including dead volume. It runs on PyLabRobot's simulator, and every dispense updates the hidden truth *with* pipetting error. Our `PlateReaderBackend` reads OD from that truth. Running out of tips or liquid stops the run with PyLabRobot's own errors. **Demo:** a 96-well dose–response grid, printed as a plate map.
4. **AutoLab drives the screen**, through whichever contract the spike chose.
   - **Plate-build batching:** a whole plate is built in one run. Each plate gets a randomised well map, recorded in the evidence, and a t = 0 read.
   - **The objective has a real trade-off, or the comparison claim is dropped.** A two-factor screen with saturating responses is what one gridded plate already solves. The objective will be either growth against nutrient cost, with high-dose inhibition, or at least four factors (nitrate, phosphate, plate temperature, light). Without that, the "optimiser vs grid" claim goes.
   - **Evidence:** the randomised layout removes edge bias while a fixed layout doesn't. Optimiser vs grid is shown only under the objective above.
5. **A live dashboard. Deferred** until slices 1–4 land: it adds no new lab-automation skill.

Later and optional: SiLA 2 Features for the liquid handler and plate reader, reusing sheet 3's server pattern.

## Slice 4 result (2026-12-18)

AutoLab ran the screen end to end through the culture contract, with no AutoLab change beyond the repin: 72 recipes on three plates (24 recipes × 4 replicate wells a plate), in about 8 s. Code: `algae_sim/lab/screen.py` (the device), `algae_sim/autolab/plate.py` (the adapter), `algae_sim/autolab/plate_campaign.py`, `configs/plate-screen.yaml`, `scripts/screen_demo.py`.

What the plan asked for, and what happened:

- **Plate-build batching: done, by queueing.** The contract sends one well's command at a time, and a robot builds a plate in one pass. The device queues commands and builds once the plate is full (or, for a part plate, once commands have stopped for 10 minutes); each plate was built in one pass (48 head movements, 120 tips).
- **Randomised well map in the evidence: done.** Plate number, physical well and commanded volumes ride on every setpoint acknowledgement.
- **t = 0 read: done by the device, not by AutoLab.** AutoLab's `inoculation_reading` is taken per experiment, straight after that experiment's own setpoints, while the other 23 experiments of the round are still sending theirs. A plate built once per round isn't built yet at that moment. The device reads the plate after the build and reports `inoculum_out_of_range` as a fault code. *For AutoLab's session, if wanted:* a round-level "all setpoints issued" point before the first reading would let the contract's own t = 0 read work for plates.
- **Objective with a real trade-off: partly.** Growth is maximised against nitrogen and phosphorus dosed (device-declared resource metrics, ADR 0006). There is no high-dose inhibition in the model, so I didn't add one. The result is a three-way trade-off surface, not an optimum: 49 of 71 usable recipes are on the front.
- **So the optimiser-against-grid claim is dropped**, as the plan said it would be without such an objective. The campaign shows the loop working, not the optimiser winning.
- **Evidence that randomising removes edge bias: not as stated.** In this model the raw vertical read, which is what AutoLab optimises, has almost no edge effect: evaporation concentrates the cells as much as it shortens the light path. With one recipe in all 96 wells, the 24 groups differ by 2 to 4 %, and which groups read high doesn't repeat from plate to plate (r ≈ 0) under either layout. A per-cm (pathlength-corrected) read does show the edge, about 14 % high at 72 h. There the fixed layout puts the same four groups on the edge of every plate (r = +0.98 between plates), and the randomised layout reshuffles them (r = +0.04). Randomising doesn't shrink the spread on one plate; it stops the bias sticking to the same recipes.
- **QC and the replicate rule work on wells.** Three injected faults: a missed aspiration (plate 1) and a contaminated well (plate 2) each cost one well of four and the recipe still counts; two missed aspirations in one recipe (plate 3) leave 2 of 4 and the recipe is rejected.

Limits specific to this slice: robot time and the deck reload between plates aren't modelled; a full plate builds 5 s after its last command and a part plate after 10 quiet minutes; wells are 100 µL to keep the reader on scale; all of it sits on the nutrient model that failed its validation check.

## Decisions

1. **First PR is slice 1 on its own** (Fable's change; it supersedes "slices 1–3").
2. **The nitrogen data comes from Pinto 2026 first**, which is open access. The OU proxy is needed only if those runs can't test the model.
3. **The PyLabRobot pin:** 0.2.2 now, and move to 1.0 when it leaves beta.

## Honest limits up front

- **Monod uptake and cell quotas are a teaching model.** Real nitrogen starvation also changes pigment, and pigment changes OD750 per gram, so OD becomes a worse proxy exactly when nitrogen runs out. The docs will say so.
- **Plate effects are illustrative**, apart from the shorter light path. Edge evaporation rates vary by plate, seal and incubator.
- **The robot is a simulator.** No collision checking beyond what PyLabRobot does, and no liquid-class tuning.
- **Three teaching models are stacked** (growth, plate, pipetting) on one weak validation, so an optimiser may only rediscover the assumptions. The write-up says this.

## Independent review (Fable, 2026-12-08): agreed with changes

1. Slice 1 is its own PR, with a regression test.
2. The AutoLab spike comes before slice 2, with the contract decision written down.
3. State the carbon/pH assumption for wells.
4. Define what replaces Xmax, and make inoculum quota and carry-over explicit.
5. Use the vertical path length; derive edge effects from evaporation.
6. Pre-register the validation rule with a null baseline, trying Pinto's N:P runs first.
7. Give the screen an objective with a trade-off or at least four factors, or drop the optimiser claim.
8. Specify plate-build batching, a per-plate randomised well map, and a t = 0 read.
9. Defer the dashboard.
