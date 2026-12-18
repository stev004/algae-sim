# Decisions and progress

[Project overview](../README.md) · [Working agreement](../AGENTS.md) · [Architecture](architecture.md) · [Model](model.md) · [Data pipeline](data-pipeline.md)

## Current handoff — 2026-12-18

**State.** `main` at `417696e` (PR #5, the robot, merged 2026-12-18). Slice 4 is built on branch `plate-screen`, not yet pushed. The [case study](case-study.md) is still the portfolio entry point; its headline numbers are unchanged.
- **Reactor and AutoLab:** culture contract v2. On `plate-screen` the pin moves from AutoLab `176cebc` to `0d11840` (controller-declared resource metrics, ADR 0006); all 72 benchmark rows checked reproduce at the new pin. AutoLab `main` has since moved to `c50bc33` (first real hardware, a named end-point metric); that isn't pinned.
- **Device:** HTTP and SiLA 2 (TLS by default) on one `DeviceService`. Run it with `device serve --sila-port N`; demo in `scripts/sila_demo.py`.
- **Model:**
  - Growth uses cited *C. vulgaris* values with self-shading ([model.md](model.md)). Against Pinto 2026, 9 of 12 runs pass at a 5 cm light path, but the temperature ranking is backwards ([validation.md](validation.md)).
  - Droop N/P limitation exists, off by default, **not validated**: the pre-registered check failed the nitrogen response, 0.66 against a measured 1.04 ([validation-nutrients.md](validation-nutrients.md)).
- **Benchmark:** +2.4 % hypervolume over random search (24 of 30 runs, p = 0.001), all from thin, cheap cultures; parallel batches of 3 on 9 reactors give about the same in 6 rounds instead of 18 ([benchmark.md](benchmark.md)).
- **Liquid-handling milestone** ([plan](plans/liquid-handling.md)):
  - slice 1 (nutrients) done;
  - the AutoLab spike is done: culture contract, plus the resource-metrics change now in AutoLab `0d11840`;
  - slice 2 (`algae_sim/plate/`, `scripts/plate_demo.py`) done;
  - slice 3 (`algae_sim/lab/`, `scripts/lab_demo.py`) done;
  - **slice 4, AutoLab drives the screen, is built on `plate-screen`** (`scripts/screen_demo.py`; entry below);
  - slice 5, the dashboard, stays deferred.
- **Checks:** `uv run pytest` (243 passed on `main`; 285 on `plate-screen`) and `uv run ruff check .`. `scripts/check_reproduction.py --runs 1` reproduces all 72 committed benchmark rows. Fresh environments need `uv sync --all-extras` first.

**Azure resources, all Steven's:**
- resource group `rg-algae-sim-pipeline` (UK South) on a free-trial subscription, holding storage account `stalgaesim1107` and its private container `raw`;
- the Data Explorer free cluster, database `algae`, with tables, views and functions from `algae_sim/azure/schema.kql`;
- the Entra user `aaduser=0f45a5f8-…;0235cd2d-…`, which has Ingestor and Viewer on `algae`;
- local addresses in `configs/azure.local.json` (git-ignored).

**Open threads.** Agreed with Steven on 2026-12-09: the first three continue in a new thread.

1. **Live cluster schema: done 2026-12-09.** All of `schema.kql` ran as one `.execute database script` (16 commands completed).
   - The old `arg_max` views couldn't be altered in place, so `EnvironmentClean` and `OdClean` were dropped and rebuilt as `arg_min` with backfill. Unique counts are unchanged: 9,766 environment rows and 266 OD rows.
   - `PipelineHealth()`: 22 batches, 20,264 rows stored, 10,032 unique, 0 sequence conflicts. Rows from before 2026-12-08 have no hash, so they aren't checked for conflicts.
2. **Anatomy guide, sheets 3–5 are stale.** An agent moves next.
   - Sources are in `docs/anatomy/0[1-5]-*.html`; the private artifacts are `9pbt6E21vkJQDsUXuX4cVF` (sheet 1), `KQJJLouuqvVG4BP67jPavV` (2), `S1JhU6K7V7frN8h9gqdirr` (3), `WW2uTkGri9Jr97nWgWaZPo` (4) and `RSzN7FNnqePTg6yiidask5` (5).
   - Sheet 3: a refused reconnect after a lost reply is now ambiguous, not retry-safe; the 30-day clock cap applies only during a hold; SiLA 2 is the second front door.
   - Sheet 4: redline 1 (Azure hides reused sequences) is fixed by `SequenceConflicts()`.
   - Sheet 5: `campaign.py` bounds are 20–34 °C.
   - Possibly add sheets for SiLA and the plate. Republish to the same artifacts.
3. **Liquid-handling slice 3: the robot.** Merged (#5, 2026-12-18). The `lab-robot` branch and the worktree `.claude/worktrees/agent-afcc5fc27ec55ebca` can be removed.
4. **The `carbon-supply` branch is pushed, with no PR.** Steven decides whether it merges.
   - It holds a CO₂ gas-transfer model, off by default. It was pre-registered in `docs/validation-carbon.md` (on that branch); the nutrient fixes are merged in, and its 225 tests pass.
   - Result: it fixes the high-N overgrowth (E10 0.92 g/L, in range) but still fails the nitrogen response (0.76 against 1.04).
   - It also found that Pinto's medium has 500 mg/L NaHCO₃, and that `carbon.py`'s fixed 8 h air exchange is inconsistent with a kLa.
   - Next science step, if wanted: growth on stored carbon after nitrogen runs out.
   - The worktree `.claude/worktrees/agent-a89be8b9e6a4442f8` can be removed once it's merged or dropped.
5. **Slice 4, AutoLab drives the screen: built** on branch `plate-screen` (worktree `.claude/worktrees/plate-screen`; entry below). Steven reviews, then it's pushed and a PR opened.
   - For Steven to decide: whether the dropped optimiser-against-grid claim and the weaker layout evidence are acceptable as the milestone's result, or whether to add a sourced high-dose inhibition term or more factors (plate temperature, light) first.
   - For AutoLab's session, if wanted: a round-level "all setpoints issued" point before the first reading, so the contract's own t = 0 read works for plates.
   - Not done: repinning to AutoLab `c50bc33`.
6. **Hand-fix exercises are parked** at Steven's request (`HAND_FIX.md`, untracked and git-excluded). Exercise 2's bug class turned up for real in `DeviceClient` and was fixed by an agent (`06f1f58`), so exercise 2 needs a new target if it's resumed.
7. **Azure free account lapses around 2026-12-14.** Steven moves next. Default: let it lapse; nothing is charged, and the storage account and blobs (regenerable from `runs/pipeline-demo`) go. The Data Explorer free cluster lasts a year. If he upgrades instead, add a £5 budget alert first.
8. **Unchanged background threads:**
   - the PyLabRobot open-source contribution (Steven's Bio-OSS session);
   - lab-automation applications (the `apply` skill);
   - later AutoLab stage-8 slices (tracked in AutoLab's `STATE.md`; on a repin, rerun the benchmark arms and expect byte-identical observations).

## 2026-12-18 — AutoLab drives the plate screen (plan slice 4)

- **Merged first:** #5 (the robot), at Steven's word. `main` is `417696e`.
- **Repinned** AutoLab `176cebc` → `0d11840`. `scripts/check_reproduction.py --runs 1`: 72 rows match.
- **Built** (branch `plate-screen`):
  - `algae_sim/lab/screen.py`: robot, incubator and reader as one device. Commands queue, are preflighted at the door, and the plate is built in one pass once it is full (5 s after the last slot, or after 10 quiet minutes for a part plate); a fresh randomised well map per plate; the device's own t = 0 read; dosing counters from commanded volumes.
  - `algae_sim/autolab/plate.py`: adapter `algae-sim-plate`. Wells are reactors, nitrate and phosphate are untracked setpoints, `nitrogen_ug` and `phosphorus_ug` are declared resource metrics, and the well map is in every acknowledgement.
  - `algae_sim/autolab/plate_campaign.py`, `configs/plate-screen.yaml`, `configs/plate-policy.yaml`, `scripts/screen_demo.py`.
- **Result:** 72 recipes on three plates through AutoLab in about 8 s; each plate one pass (120 tips); three injected faults fail the right wells, and one recipe is rejected at 2 of 4 wells. Reproducible run to run.
- **Findings** ([plan](plans/liquid-handling.md#slice-4-result-2026-12-18)):
  - AutoLab's own t = 0 read can't be served by a plate built once per round, so the device does it.
  - The optimiser-against-grid claim is dropped: 49 of 71 usable recipes sit on the trade-off front.
  - The raw vertical read has almost no edge effect, so the layout barely matters for what AutoLab optimises. A per-cm read is about 14 % high on the edge; there a fixed layout repeats the bias on the same groups every plate (r = +0.98) and the randomised one reshuffles it (r = +0.04).
- **Tests:** 42 new (21 device, 21 adapter and campaign); 285 pass.

## 2026-12-09 — The robot (plan slice 3)

- **Built** (branch `lab-robot`): an optional `lab` extra pinned to PyLabRobot 0.2.2, using only its non-deprecated names (checked by running the demo with deprecation warnings as errors). `algae_sim/lab/` holds:
  - a STARlet deck: tips, four 200 mL troughs, a Corning 360 µL plate and a plate reader;
  - recipes compiled into 8-channel steps, with the inoculum last and fresh tips for it;
  - a preflight that checks tips, trough volume plus dead volume, tip range and well capacity;
  - a run in which PyLabRobot books commanded volumes and `Plate` receives delivered ones;
  - a `PlateReaderBackend` reading OD750 from the truth plate.
- **Design choice:** the preflight checks the *setup sheet* (what the operator says is loaded). PyLabRobot's trackers stand in for the robot's run-time tip and liquid sensing, so a wrong deck fails mid-run with PyLabRobot's own `NoTipError` or `TooLittleLiquidError`. Tests cover both.
- **PyLabRobot findings:** its volume tracker has no dead volume and lets a protocol drain a trough to zero, so dead volume is ours. Tip and volume tracking are process-wide switches. `PlateReader.read_absorbance` warns unless `use_new_return_type=True`. The chatterbox backend prints every movement; the demo hides it unless `--chatter`.
- **Demo:** `scripts/lab_demo.py` builds 96 wells in 47 head movements with 119 tips, about 3 s in all. The day-4 map shows the scarcer of N and P setting the ceiling, and high-N, high-P wells saturate the reader. Pipetting error, dead volume and plate effects are illustrative.

## 2026-12-09 — Review fixes, merges, carbon supply, AutoLab resource metrics

- **Decision (Steven):** keep the nutrient model illustrative and move on to the plate; have carbon supply modelled for real by a subagent in parallel; do the AutoLab change in the real `~/Documents/autolab` repo, not a nested worktree; merge the stacked PRs; carry the schema, Anatomy and slice 3 into a new thread.
- **Review fixes before merging (Codex, PRs #3 and #4):**
  - Growth and death are now separated in `step_nutrients` (`f56f4f0`). Dead cells take their quota; **maintenance respiration doesn't**. A first fix treated all loss as death, which drained nitrogen from stalled cultures until they shrank fourfold; it was caught by rerunning the pre-registered check, and the registered numbers are unchanged.
  - Uptake is capped at the cells' capacity, which mattered for phosphorus at steps over about 300 s.
  - Plate (`f64360d`): part-steps carry over between `advance` calls; an overfill from pipetting error spills and is logged as `spilled_ul`; grazed cells take their nutrients with them.
- **Merged:** #2 (SiLA 2 and fixes), #3 (nutrients), #4 (plate) into `main` (`f132235`); CI was green on each head.
- **Carbon supply** (subagent, branch `carbon-supply`, pushed): rules committed first (`ae2cb8d`), then parameters, code and results. It passes the E10 cap, early growth and day-14 accuracy, and fails the nitrogen response (0.76). Carbon only partly explains the Pinto cap.
- **AutoLab:** controllers can declare resource metrics (AutoLab ADR 0006, commits `e4ba8c5` and `e844958`, merged to AutoLab `main` at `0d11840` by its session). algae-sim's adapters are unaffected until the repin.
- **Anatomy guide:** five blueprint sheets, published as private artifacts; sources committed in `docs/anatomy/` (see open thread 2).

## 2026-12-08 — The plate as a simulated instrument (plan slice 2)

AutoLab spike done: the culture contract fits, and a nutrient-cost objective needs AutoLab to accept resource metrics a controller declares (recorded in the plan; for AutoLab's own session). `algae_sim/plate/` (standard library) holds the 96-well truth, pipetting with error (commanded vs delivered, logged), edge-heavy evaporation, growth with the liquid height as the light path, faults, and a vertical-read plate reader. `scripts/plate_demo.py` runs a 12-level nitrate dose-response; 96 wells for 4 days take about 1 s. Nutrients stay illustrative (Steven, 2026-12-08). A subagent is modelling carbon supply on its own branch.

## 2026-12-08 — Nutrient-limited growth (plan slice 1): built, checked, not validated

Droop N and P limitation in `nutrients.py`, off by default (the default batch's outputs are pinned, and all 72 benchmark rows reproduce). The rules were committed before the run, then the parameters, then the code ([validation-nutrients.md](validation-nutrients.md)). Against Pinto 2026's N:P runs it passes nitrate and phosphate removal and does no harm to early growth, but **fails the nitrogen response**: 0.66 against a measured 1.04. No published quota fixes it, because the high-N run overgrows once the logistic cap is off. Likely carbon (air-only aeration), not nitrogen, capped those cultures. The next step is Steven's call: model carbon supply, or keep nutrients as an illustrative feature for the plate screen.

## 2026-12-08 — SiLA 2 server, and four fixes found while writing the Anatomy guide

**SiLA 2** (Steven's go-ahead, 2026-12-08). The device can now also be driven as a SiLA 2 server: `device serve --sila-port N`, three Features over the same `DeviceService.handle`, SDK `sila2==0.14.0` (the current release, checked on PyPI) in a new optional `sila` extra; the core stays standard-library only. Tested with the SDK's own client, including the CLI path and persistence across a restart. TLS by default, with a self-signed certificate and server UUID kept across restarts. SiLA's LockController was considered and not used: it locks the whole server, while this bank is shared per reactor. See [architecture](architecture.md#sila-2-front-door-roadmap-item-6).

**Fixes** (branch `code-fixes`, each with a test that failed first):
- *Remote client:* a reused keep-alive connection that got no reply, followed by a refused reconnect, was reported `Unreachable`, which AutoLab treats as retry-safe, although the first request may have reached the device. It now stays ambiguous, and the error counts real HTTP requests.
- *Device clock:* the audit's 30-day cap on one clock move refused every campaign on a lockstep device idle for over a month; the crash-and-resume test began failing on 2026-12-01 for that reason. The cap now applies only during a hold, plus a one-year-ahead-of-today limit against typos.
- *Azure:* rows carry the local store's content hash; `SequenceConflicts()` lists sequence numbers reused with different content and `PipelineHealth()` counts them, instead of the views silently keeping the first copy. A live cluster needs `schema.kql` re-run.
- *campaign.py:* searched 20–36 °C; now the culture config's 20–34 °C, pinned by a test.

## 2026-11-16 — External audit: safety fixes and corrected claims

An audit written as if by a lab-automation lead reproduced real gaps. The fixes are on branch `audit-fixes`; the case study's section 6 lists them.
- **Device:**
  - hold ownership;
  - payload-checked idempotency;
  - truly latching trips, with an operator release;
  - an independent hardware cutout and a stuck-on heater fault;
  - a 96 h watchdog and a bounded clock;
  - fsynced state;
  - 500 replies instead of dropped connections;
  - non-loopback hosts refused without `--allow-remote`.
- **Pipeline:**
  - sequence numbers never reused after state loss or rollback;
  - a mismatched "duplicate" quarantined as `sequence_conflict`;
  - the uploader acknowledges only well-formed replies and detects a replaced log;
  - fsync on raw batches;
  - Azure views keep the first copy, like the local store. A live cluster needs `schema.kql` re-run.
- **Claims corrected:**
  - Validation: a constant growth rate passes 11 of 12. The 5 cm light path came in with the rerun. Vessels have a 3 L working volume, and I_k is inconsistent with μmax.
  - Benchmark: the edge is in thin, cheap cultures, and nothing is cheaper at OD ≥ 1.0. The permutation test now uses the median.
  - Re-analysis: `scripts/audit_checks.py`.
- **CI:** per-test and job timeouts, the crash-and-resume demo, and a check that a fresh benchmark run reproduces the committed rows.
- **AutoLab's findings** (the safe-state sweep isn't fault-isolated, no single-writer lock, surviving mutants, seeding) are fixed in AutoLab `176cebc`, fast-forwarded to AutoLab main on 2026-11-19. algae-sim pins that commit.
- **Repin consequences:**
  - The new seed scheme changes every optimiser proposal, so the benchmark was rerun: +2.4 % instead of +2.9 %, and the same conclusions.
  - The demo's heater faults moved to start-up experiments 1 and 4, because 5 and 6 now sit near room temperature, where a dead heater is harmless.
  - The Azure chart in the case study is from the earlier campaign.
- **Open, needs Steven:**
  - whether to fix I_k (it changes every benchmark number);
  - whether to re-run `schema.kql` on the live cluster.

## 2026-11-15 — Parallel reactor batches (AutoLab stage 8)

- **Decision (Steven):** do Stage 8's first slice. He delegated the design review to the algae-sim session.
- **Design:** AutoLab ADR 0005 was reviewed and approved with two requests:
  - verify Optuna's `constant_liar` with 3 objectives and `constraints_func` (done, and tested);
  - report round, slot and the effective random start-up per experiment (done: `culture report` → `batching`).
- **Merge:** Steven approved the merge and push in the AutoLab session. Code `16636dc`, main `796aed3`; AutoLab CI passed. algae-sim now pins `796aed3`.
- **Regression:** the original 90 benchmark campaigns reproduce byte-identical on the new pin, so `batch_size: 1` is unchanged.
- **Batch arm:** `run_config("batch", …)` uses `batch_size: 3`, 9 reactors (in both `culture_design` and the controller settings), the same seeds, budget and start-up.
- **Result** (30 runs, 540 of 540 experiments passed QC):
  - at equal experiments, no detectable difference from one at a time (15 of 30, p = 0.45);
  - at equal culture time (6 rounds), batching is ahead in 30 of 30 (+0.042 hypervolume);
  - new chart: `docs/images/benchmark-batch*.png`. The strategy charts are byte-identical to before.
- **Finding:** the planned "rounds to reach the median" measure was ill-posed, because about half the runs miss a median by definition. It was dropped and documented; equal-experiments answers the question.

## 2026-11-15 — Case study and diagrams

- Added `docs/case-study.md`, linked at the top of the README: the system, one experiment, results (benchmark, validation, pipeline) and the Azure setup.
- **Decision (Steven):** the first Mermaid diagrams were too busy. They were replaced by two house-style SVGs (loop, Azure) in light and dark, drawn by `scripts/draw_diagrams.py` and checked by rendering before committing.
- Added a chart queried live in Data Explorer (`HoldSummary()` rendered as a column chart), cropped to hide account details: `docs/images/azure-data-explorer-chart.png`.
- Fixed stale architecture notes: seeding, and Azure no longer "planned". Corrected an overstated claim; it's AutoLab's *source* that has no simulator-specific code (checked).

## 2026-11-15 — Azure pipeline

- **Decisions (Steven):**
  - a new free account, for its hard spending cap;
  - the free Data Explorer cluster as the store;
  - UK South;
  - a £0 ceiling.

  He set up the resources himself in the portal.
- **Finding:** the free trial refuses Flex Consumption Functions, contrary to the docs. **Decision:** no Function; the laptop uploader writes to Blob and Data Explorer directly, signed in with Entra ID, so no keys exist.
- **Finding:** the free cluster refuses streaming ingestion (403) from an Entra ID user, even with the Ingestor role. **Decision:** queued ingestion, with a 30 s batching window.
- **Finding:** the Azure sign-in is a different principal from the Microsoft account that created the cluster. Steven granted it Ingestor and Viewer, least privilege. Permission errors now stop the uploader rather than retrying forever.
- **Result:**
  - the full demo capture went up in about 32 s, and a full replay was absorbed by the dedupe views (10,032 unique messages kept);
  - `HoldSummary()` matches the local report on all 45 holds.

## 2026-11-14 — Self-shading

- **Decision:** add Beer–Lambert self-shading, but not a carbon limit. The simulated reactor always doses CO₂, so a carbon limit would only fit the validation's air-only case.
- **Source:** k = 0.228 m²/g from Kuhfuß et al. 2022 (*C. vulgaris*, read and checked), not tuned to the validation data. The light path is 5 cm, illustrative, set before rerunning. The light response is averaged over 16 layers (within 0.002 of a fine reference).
- **Effect:** dense cultures now need more light; the demo's best culture moved to 278 µmol/m²/s, and ODs are lower and more realistic. All faults still fail QC, and the pipeline still matches.
- **Validation rerun:** 9 of 12 runs pass at 5 cm (median ratio 1.05×, was 2.1×). The result moves with the unreported vessel depth (5 of 12 at 3 cm, 8 of 12 at 8 cm). The temperature ranking is still backwards (−0.77).
- **Benchmark rerun:** +2.9 % hypervolume vs random search (22 of 30, p < 0.001), still no denser cultures; +13.5 % vs grid. The conclusion held through the model change.

## 2026-11-14 — Out-of-sample check against real data

- **Decision:** test the growth model against an independent experiment, with the rules fixed in advance: no fitting; pass if the early growth rate is within ±30 %. The data are Pinto et al. 2026, *Mar. Drugs* 24:124 (CC BY): *C. vulgaris* CCAP 211/11B, 12 batch runs at 18–32 °C, 55 µmol/m²/s, air only.
- **Result: fails.**
  - 0 of 12 runs pass; the model grows a median 2.1× too fast early, and its day-14 biomass is 2.3× too high.
  - It ranks temperatures nearly backwards for this strain (rank correlation −0.77): the strain grew best at 18–20 °C.
  - Likely causes: no light shading, no carbon limit under air-only aeration, no nitrogen limit, and a strain cooler-loving than the pooled parameters (consistent with Serra-Maia 2016, same strain).
- **Decision:** document rather than tune. A fix needs new mechanisms checked against a different dataset. The benchmark's limits now cite this.

## 2026-11-13 — Optimiser benchmark

- **Decision:** benchmark AutoLab's optimiser against random search and a grid. 30 paired runs per method, 18 experiments each. Score with 3-D hypervolume against a reference point from device limits only, plus best OD750; use distribution-free paired statistics.
- **Finding (from the AutoLab session):** AutoLab seeds each trial's sampler with campaign seed + index, so adjacent campaign seeds share start-up designs. Benchmark seeds are spaced 1000 apart.
- **Decision:** AutoLab gained an optional `optimization.grid_levels` setting (commit 780937b, approved by Steven) so a grid can name its levels. algae-sim now pins AutoLab `26bfc8b`, which adds only a README line on top.
- **Result:**
  - Against random search, the optimiser gives +2.5 % hypervolume (22 of 30 pairs better, 95 % CI +0.0011 to +0.0221, p < 0.001) but no difference in best OD (p = 0.80).
  - Against the grid, it gives +13.4 % hypervolume (30 of 30) and +5.1 % best OD.
  - On this smooth simulated surface random search is a strong baseline. Limits are in benchmark.md.
- **Sensitivity:** with 4 random start-up experiments instead of 8, the edge over random search grows to +5.5 % hypervolume (25 of 30). Comparing 4 against 8 directly is not significant (p = 0.13). The pre-chosen 8 stays the headline.

## 2026-11-11 — Charts redesigned for GitHub

- **Decision (Steven):** replace the one busy campaign chart with three single-message charts (`progress`, `tradeoffs`, `qc`) in light and dark, with titles that state the result, drawn by `algae_sim/autolab/plot_campaign.py`.
- A styling pass: layout measured in inches, a quieter QC grid, and colour-blind-checked colours. Fixed muddy, chopped text by turning off font hinting and rendering at 200 dpi (fc59f0f).

## 2026-11-11 — Chlorella light and pH from primary sources

- Read the full texts through Steven's OU Library access (values and citations only go into the repo): Choi & Lee 2011, Serra-Maia et al. 2016, Schwaderer et al. 2011 (web appendix), Bernard & Rémond 2012.
- **Decision:** replace the Steele light curve with the curve Schwaderer et al. fitted to *C. vulgaris* data (I_opt 142, I_k 23.5). Bright light now costs some growth (0.84 at 400 µmol/m²/s) rather than most of it (0.46).
- **Decision:** pH limits 3.0 / 7.5 / 9.0 from Choi & Lee's measurements (was 5.5 / 7.8 / 10, illustrative). Low pH is no longer bad for growth, only expensive in CO₂; high pH is now the risky side.
- **Finding:** Choi & Lee's temperature data, which the model was not built from, matches the pooled temperature curve to within about 0.1 at every point.
- **Finding:** the demo's best culture is now 29.9 °C, 234 µmol/m²/s, pH 7.55, and the optimiser concentrates on pH 7.3–7.85. All four faults still fail QC.

## 2026-11-11 — Chlorella vulgaris parameters

- **Decision:** replace illustrative growth values with published *C. vulgaris* values, each cited with a confidence level in model.md. They are literature-typical, pooled across strains, not a fit to one strain; the model is still not validated.
- **Finding:** the old illustrative μmax (0.08 /h) was already in the published range. The biggest changes are the temperature range (now 2.2 / 28.9 / 42.8 °C), the OD calibration (3.2 per g/L, so ODs read about 1.6× higher) and Xmax (2.3 g/L).
- **Finding:** on the new parameters the demo optimiser's best culture (29.7 °C, 147 µmol/m²/s, pH 7.95) lands next to the published optima (28.9 °C, 142, 7.8). All four injected faults still fail QC as designed.
- **Open:** the Steele light curve over-penalises bright light compared with Pozzobon 2022, and pH_min is probably too high. Both need full texts we haven't read (listed in model.md).
- Added a plain statement to the README that the code was written by AI agents under Steven's direction.

## 2026-11-11 — Reproducible campaigns

- **Finding:** rerunning the demo gave slightly different charts. The device seeded each culture from AutoLab's experiment ID, and AutoLab mints fresh random IDs for every campaign, so measured OD drifted by about ±0.02 and the optimiser's later choices diverged. Chart drawing itself was already deterministic.
- **Decision:** seed each culture from the device seed, the reactor and that reactor's culture (hold) number, which the device already persists. That is how a lab labels runs, and it depends on nothing the client sends. A test runs a campaign twice and compares the PNG bytes.
- **Finding:** the double heater fault sat in experiment 14, chosen by the optimiser. Once results changed, it picked 20.5 °C there, where a dead heater is harmless next to the 20 °C room, and QC rightly passed it. The fault moved to start-up experiment 6 (31.6 °C), whose conditions come from the seed alone.
- **Finding:** with the new seeds the pipeline stopped flagging the hold 11 trip. Trips were only visible in the 10-minute samples, AutoLab safes a tripped reactor within minutes, and safe-state samples are excluded, so detection had depended on a sample landing in that gap. **Decision:** the device logs an extra environment sample the moment a trip fires, like a real alarm log, without moving the regular schedule. Device state version 3, because a batch now remembers its last trip state.

## 2026-11-11 — Culture contract v2: pH held by CO2

- **Decision (agreed with the AutoLab session and Steven):** pH is held by the device, not set independently. The optimiser chooses a pH setpoint; CO2 used is a measured consumption, like energy. Nitrate, dissolved O2 and stirring are out of scope.
- **Decision:** the device manifest is the single source of truth for variable names, units, ranges, resolution, protection limits and resources. AutoLab only intersects them with its policy. The table lives once in `device/core.py` and both adapters convert from it.
- **Decision:** a command must name exactly the device's variables. Unknown and missing names are both refused by the firmware, not the adapter, so the refusal is the device's own.
- **Decision:** the carbon model is one lumped buffer coefficient plus gas exchange towards an air-equilibrium pH (8.6). Gas exchange is what makes low pH cost CO2, giving the optimiser a real trade-off. pH_air is set above the campaign's range so every campaign setpoint is holdable; at 9.0 a young culture can't be held up, which QC correctly rejects.
- **Decision:** the low-pH trip closes a separate supply shutoff, so protection still works when the dosing valve itself is stuck open. A high-pH trip is an alarm only, as there's no base dosing.
- **Decision:** pickled device state is versioned; older state files are refused rather than misread. The capture schema went to v3 and the parser accepts only v3, since the local pipeline holds no data worth migrating.
- Fault-injection demo gained experiment 11: reactor-1's CO2 valve sticks open, the device trips on low pH, and AutoLab stops and rejects that replicate while 2 of 3 still pass.

## 2026-11-10 — Local data pipeline

- **Decision:** build the pipeline locally first, standard library only. Each stage has a narrow interface so the Azure version swaps storage and hosting, not rules. The local version is a stepping stone; Azure is the target.
- **Decision:** the device captures to an append-only log; a separate uploader moves it. The log is the buffer, a byte-offset cursor records acknowledgements, and delivery is at-least-once with dedupe on `(device_id, sequence)`.
- **Decision:** capture records what the device measured (periodic environment samples plus actual OD readings). It takes no extra OD readings, so capture can't change AutoLab's results.
- **Decision:** keep raw batches as received, before parsing, so clean tables can be rebuilt if a rule changes. Rejected lines are stored with a reason, never dropped silently.
- **Finding:** the uploader at first treated "capture log doesn't exist yet" as idle and quit before the campaign started. A missing log now means "waiting".
- Checked current Azure pricing and free tiers (Functions Flex Consumption, Data Explorer free cluster, SQL Database free tier, IoT Hub Free, the free account, budgets). Recorded in data-pipeline.md.

## 2026-11-09 — The reactor as a device

- **Decision:** extract the firmware (`DeviceCore`, stdlib only) and host it either in-process or in an HTTP service, so the two adapters can't drift apart.
- **Decision:** stdlib `http.server` + JSON, keep-alive, localhost only. No framework, no new dependencies.
- **Decision:** the device owns its clock. Lockstep mode for tests; paced mode for realism. The adapter reconciles AutoLab's simulated clock with the device clock in both directions.
- **Decision:** network failures are classified (unreachable / no reply / refused); lost replies are resolved by idempotent resend; persistent silence is ambiguous.
- **Decision:** injected faults are device settings (`configs/device-settings.json`), since they belong to the hardware, not to the campaign.
- **Finding:** at 7200× and 1800× the resume demo failed QC. AutoLab's restart (4–20 real seconds) was 4–10 simulated hours of unwatched culture, and sequential setpoint commands skewed reactor start times beyond the 10-minute reading window. The demo now runs at 900× with 75% telemetry coverage and prints the observed gap.

## 2026-11-09 — Made shareable

- **Decision:** pin AutoLab by exact GitHub commit, never by local path, so anyone can clone and run it, and parallel AutoLab work can't break it.
- Added CI, `scripts/demo.sh`, `algae_sim.autolab.plot_campaign` (charts straight from AutoLab's evidence database) and README images.
- Note: campaign numbers differ slightly between separate campaigns because AutoLab gives each campaign new IDs and culture seeds come from experiment IDs. A rerun or resume of the *same* campaign is identical.

## 2026-11-09 — Stage-6 completion update

- **Decision:** fault injection is per reactor and per hold (`heater_faults`, `culture_crashes`), replacing the global batch counter, so individual replicates can be targeted.
- **Decision:** replicate seeds come from the experiment ID plus the reactor ID.
- Telemetry reports `active_command_id`. Because the simulated reactors don't outlive the process, AutoLab resume safely ends the hold; this is documented as a known limitation.
- Reactor gained a culture-crash fault (biomass loss from a set hour) to exercise AutoLab's contamination screens.
- Earlier the same day an editable `../autolab` dependency broke the end-to-end test when the parallel AutoLab session changed the config format, and my commit went in with that test failing because piping pytest through `tail` hid it. AutoLab is now always pinned to a commit, and test exit codes are checked before committing.

## 2026-11-09 — AutoLab culture controller

- **Decision:** implement AutoLab's `CultureEnvironmentController` here (as `algae-sim-reactor`), not in AutoLab, so AutoLab stays free of any particular device. The OD probe is integrated through `IntegratedCultureSensor`.
- **Decision:** the adapter advances the simulation lazily to the clock's `now()` on every call, rather than subscribing to clock events, so the same code would work with a wall clock.
- **Decision:** each accepted setpoint command starts a fresh batch. The seed comes from the experiment ID so it's resume-safe. Fault injection is through adapter-owned `settings` in the campaign config.
- Reactor gained a safe state (heater and lights off) and running light-energy totals. The OD sensor can now take an external clock and any reactor lookup.

## 2026-11-08 — Refocus

- **Decision:** algae-sim becomes AutoLab's simulated bioreactor, which matches AutoLab roadmap stage 6 (biological culture). The 5-device Azure fleet plan is dropped. The Azure work shrinks to a separate, optional instrument-data pipeline demonstration.
- **Decision:** move from hand-coded learning steps to agent-built, Steven-reviewed slices with walkthroughs (see AGENTS.md). Steven wants to understand and explain the engineering, not hand-type it.
- **Decision:** integrate through AutoLab's existing seams only: the `autonomous_lab.sensor_adapters` entry point and the ask/tell optimiser. AutoLab is pinned to pushed commit `97561db` (v0.5.0) and its repo is untouched; at the time it had someone else's uncommitted work in progress.
- **Decision:** switched to a uv-managed project on Python 3.12 (matching AutoLab). The core package stays standard-library only; AutoLab and matplotlib are optional extras.
- Replaced `thermal_sim.py` with the `algae_sim` package. The milestone-1 check (30.25 °C after 10 minutes at full heat) is kept as a test.
- Known gap: the demo loop does its own execution step because AutoLab v0.5's campaign runner is assay-specific. See architecture.md.

## 2026-09-20 to 2026-10-01 — Milestone 0–1 (historical)

Set up the repository and venv. Built and hand-studied a one-second Euler thermal model with fixed heater input, plus 8 unittest checks: equilibrium at 40 °C, agreement with the exact solution, and history recording. The full history is in Git.
