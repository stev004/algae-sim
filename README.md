# algae-sim

[![CI](https://github.com/stev004/algae-sim/actions/workflows/ci.yml/badge.svg)](https://github.com/stev004/algae-sim/actions/workflows/ci.yml)

**A simulated algae photobioreactor that behaves like lab hardware, so a closed-loop lab system can be built and tested before any hardware exists.**

It plugs into [AutoLab](https://github.com/stev004/autolab), a closed-loop experimentation platform, through the same interfaces a real bioreactor would use:

- AutoLab's optimiser proposes growth conditions: temperature, light and pH.
- The device declares its controlled variables, ranges and protection limits; AutoLab reads them rather than assuming them (AutoLab's culture contract v2).
- AutoLab validates them and sends a bounded setpoint command to each replicate reactor.
- The reactor's own on-device controller holds those conditions while AutoLab polls telemetry and OD750 readings.
- AutoLab QCs every replicate, learns from the passing ones and records everything as evidence.

AutoLab never touches the heater or the CO2 valve: the device owns its own control and protection. pH is a setpoint the device holds by dosing CO2, and the CO2 it uses is metered like energy.

One demo campaign: 20 experiments × 3 replicate reactors = 60 simulated 36-hour cultures, in seconds. The charts are drawn from AutoLab's own evidence database.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/progress-dark.png">
  <img alt="Final OD750 per experiment: random start-up trials, then the optimiser's choices, with the best result so far rising to OD 1.29" src="docs/images/progress.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/tradeoffs-dark.png">
  <img alt="Growth against energy used and against CO2 used, with the best trade-offs highlighted" src="docs/images/tradeoffs.png">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/qc-dark.png">
  <img alt="Pass or fail for every reactor in every experiment, with the reason for each failure" src="docs/images/qc.png">
</picture>

> Growth parameters are drawn from published *Chlorella vulgaris* literature, with every source and its confidence listed in [the model notes](docs/model.md#where-the-numbers-come-from). They are literature-typical values, not a fit to one strain; the carbonate buffer is still illustrative. The model is **not validated**: [checked against a real experiment](docs/validation.md), it gets the typical growth rate about right once self-shading is included (a constant growth rate does as well), but prefers warmer temperatures than the measured strain. Nothing here predicts real algae behaviour. AutoLab's evidence marks every reading as coming from a simulated sensor.

**New here? Start with the [case study](docs/case-study.md)**: the architecture, the results and the Azure setup on one page, with diagrams.

## Benchmark: does the optimiser help?

30 paired runs each of AutoLab's optimiser, random search and a grid, 18 experiments per run. On the simulated reactor, the optimiser scores **2.4 % higher than random search on the combined growth/energy/CO₂ score** (better in 24 of 30 pairs, p = 0.001), and beats the grid on both counts. The edge comes from cheap, thin cultures: at a useful density (OD ≥ 1.0) it finds nothing cheaper than random search, and no denser cultures. With AutoLab's parallel batches (3 conditions at once on 9 reactors), the optimiser reaches the same result in **6 rounds of culture instead of 18**. Real hardware adds drift, failures and noisier biology that could erase an edge this small. Method, statistics and limits: [docs/benchmark.md](docs/benchmark.md).

## Quick start

Needs [uv](https://docs.astral.sh/uv/). uv fetches Python 3.12 and a pinned AutoLab commit itself.

```sh
git clone https://github.com/stev004/algae-sim.git && cd algae-sim
./scripts/demo.sh            # full AutoLab culture campaign → charts in runs/demo/charts/
uv run pytest                # tests, including an end-to-end campaign
```

**The reactor as a real device.** Run the reactor bank as its own long-running service. Then crash AutoLab partway through a culture and watch it resume:

```sh
./scripts/resume_demo.sh              # SIGKILL AutoLab 13 h into a 36 h hold, restart, resume
OUTAGE_S=60 ./scripts/resume_demo.sh  # a long outage: AutoLab resumes, but QC rejects the run
```

**The data pipeline.** Capture → move → parse/validate → store → analyse, locally:

```sh
./scripts/pipeline_demo.sh   # pipeline down mid-campaign, backlog drains, replay dedupes,
                             # bad lines quarantined, its flags match AutoLab's QC
```

Or by hand:

```sh
uv run python -m algae_sim device serve --speed 900 --settings configs/device-settings.json --state runs/device
uv run python -m algae_sim device status          # in another terminal
```

then point a campaign at it with `configs/culture-device.yaml`.

**SiLA 2.** The same device can also speak SiLA 2, the lab-automation industry's open instrument standard (gRPC, capabilities described as Features). One process, two front doors, one set of rules:

```sh
uv sync --extra sila
uv run python -m algae_sim device serve --speed 3600 --sila-port 50052
uv run python scripts/sila_demo.py --port 50052   # in another terminal: features, a live
                                                  # RunCulture, two refusals by name
```

The connection is TLS, as the standard expects: on first start the device makes a self-signed certificate and keeps it (`runs/sila-tls/`, or `STATE/sila-tls/` with `--state`), so it stays the same server to its clients across restarts.

**A liquid-handling robot.** A Hamilton STARlet on [PyLabRobot](https://github.com/PyLabRobot/pylabrobot)'s simulator builds a 96-well nitrate × phosphate grid, checking tips and stock volumes (with dead volume) before it moves. PyLabRobot books what it was told to pipette; the simulated plate receives what a pipette with error delivered. A PyLabRobot plate reader, backed by algae-sim, reads the wells as they grow:

```sh
uv sync --extra lab
uv run python scripts/lab_demo.py   # preflight, commanded vs delivered, day-4 plate map
```

**AutoLab drives the screen.** AutoLab proposes nitrate and phosphate levels, 24 recipes a round; the robot builds each round as one plate with 4 replicate wells per recipe, shuffled over the plate; a plate reader reads OD750 daily; AutoLab's QC decides which wells count. Nutrient dosed is an objective to minimise, next to growth:

```bash
uv sync --all-extras
uv run python scripts/screen_demo.py   # three plates through AutoLab, then a layout check
```

It makes no optimiser-against-grid claim: with two saturating nutrients, most recipes are trade-offs, not winners ([what the run showed](docs/plans/liquid-handling.md#slice-4-result-2026-12-18)).

One reactor batch on its own, with a plot:

```sh
uv run python -m algae_sim run --setpoint 30 --light 150 --plot runs/batch.png
uv run python -m algae_sim run --heater-fails-after 6 --plot runs/heater-fail.png
```

## What it demonstrates

| Idea | Where |
|---|---|
| **True state, measurement, decision and actuation kept separate.** Controllers and AutoLab only ever see noisy, quantised sensor readings | `reactor.py`, `instruments.py` |
| **The device owns safety.** An on-board thermostat with a fail-safe on lost readings and an over-temperature trip that latches until an operator releases the reactor. An independent hardware cutout that doesn't share the thermostat's probe, so a probe reading low or a heater stuck on can't defeat it. A pH controller that doses CO2, closes the valve on a lost reading and latches the supply shut on a low-pH trip, even past a stuck-open valve. A watchdog that ends any hold at 96 h. Works with AutoLab disconnected | `control.py`, `instruments.py`, `device/core.py` |
| **One client per reactor.** Each hold has an owner, and another client can't replace it or restart a reactor someone else made safe. That guards against accidents, not attacks: there is no authentication, so the services refuse a non-loopback address unless told otherwise | `device/core.py`, `cli.py` |
| **Coupled variables, honestly modelled.** pH and CO2 aren't independent knobs: photosynthesis raises pH, CO2 lowers it, gas exchange pulls it towards air equilibrium. So a lower pH costs more CO2, and the optimiser trades growth against energy and CO2 | `carbon.py` |
| **A commandable-device adapter.** Declares named controlled variables, refuses commands that name unknown or missing ones, re-checks its own limits, acknowledges the values it actually applied, reports only attested telemetry, honours safe state, tracks the command it holds | `autolab/controller.py` |
| **A read-only instrument adapter.** OD750 probe with open, self-test and calibration checks, and identity-bound evidence | `autolab/sensor.py` |
| **Simulated time.** Follows AutoLab's clock, so a 36-hour hold runs in well under a second; AutoLab refuses a skipping clock unless the device declares itself simulated | `autolab/controller.py` |
| **A device that outlives its client.** The reactor bank runs as its own HTTP service with persisted state. It keeps holding while AutoLab is down, and AutoLab resumes the hold after a crash | `device/service.py`, `scripts/resume_demo.sh` |
| **Honest failure semantics on a network.** "Never reached the device" is reported differently from "sent, no reply". Lost replies are resolved by resending the same command ID, which the device recognises and doesn't apply twice; a reused ID with a different request is refused. Persistent silence is reported to AutoLab as ambiguous | `autolab/remote.py`, `device/core.py` |
| **Fault injection to prove QC.** Per-replicate heater failures, culture crashes and stuck CO2 valves. AutoLab's per-replicate QC and its 2-of-3 replicate rule catch them | `configs/culture-algae-sim.yaml` |
| **A data pipeline that doesn't lose data silently.** The device logs what it measured and never reuses a sequence number, even after losing its state. A separate uploader buffers through outages, and only moves on once a reply confirms the batch. The ingest keeps raw batches, validates every line, quarantines bad ones with a reason, and dedupes resends by device and sequence. A "duplicate" that carries different data is quarantined as a conflict, not dropped | `pipeline/`, `scripts/pipeline_demo.sh` |
| **Speaks the industry standard.** A SiLA 2 server exposes the device as three Features (culture control, safety, monitoring). Holds are commands, a culture run is an observable command with live progress, and the device's refusals (`ReactorOwned`, `ProtectionLatched`, `CommandIdReused`, …) are SiLA Defined Execution Errors a client can catch by name. It calls the same dispatcher as the HTTP API, so no rule is written twice | `sila/`, `scripts/sila_demo.py` |
| **Reproducibility.** Seeded instruments; each culture's seed is the device seed, the reactor and that reactor's culture number, so rerunning a campaign gives byte-identical evidence and charts | `reactor.py`, `device/core.py` |

The injected faults in the demo config:

| Experiment | Fault | AutoLab's verdict |
|---|---|---|
| 1 | reactor-2's heater fails at hour 4 | That replicate fails `temperature_control`; 2 of 3 pass, so the experiment counts |
| 4 | reactor-1's and reactor-2's heaters fail | Only 1 of 3 passes, so the experiment fails QC and isn't learned from |
| 9 | reactor-3's culture crashes at hour 12 | Contamination screen `growth_plausible` flags the OD drops; 2 of 3 pass |
| 11 | reactor-1's CO2 valve sticks open at hour 4 | The device trips on low pH and latches the CO2 off; AutoLab stops that replicate (`no_protection_trip`, `control:ph`); 2 of 3 pass |

## Layout

| Path | What it does |
|---|---|
| `algae_sim/thermal.py` | Heat balance of one well-mixed vessel |
| `algae_sim/growth.py` | Educational growth model: temperature, light and pH responses, photoinhibition, crowding, heat-stress death |
| `algae_sim/validation.py` | Out-of-sample check of the growth model against a published *C. vulgaris* experiment |
| `algae_sim/carbon.py` | Simplified pH/CO2 model: photosynthetic uptake, CO2 dosing, gas exchange; cardinal pH growth response |
| `algae_sim/instruments.py` | Noisy, quantised temperature, pH and OD750 sensors with dropouts; a heater and a CO2 valve that can fail |
| `algae_sim/control.py` | Hysteresis thermostat with fail-safe and over-temperature trip; pH controller with fail-safe and low/high pH trips |
| `algae_sim/reactor.py` | One step: sense → decide → actuate → physics; telemetry, energy, safe state, fault injection |
| `algae_sim/records.py` | `run.json` and `telemetry.jsonl`, the instrument-capture format |
| `algae_sim/device/` | Device firmware (`core.py`: reactor bank, limits, idempotent commands, device clock) and the HTTP device service (`service.py`) |
| `algae_sim/nutrients.py` | Nitrogen and phosphorus limitation (Droop cell quotas), off by default; illustrative, not validated |
| `algae_sim/plate/` | A 96-well plate as a simulated instrument: wells' true contents, pipetting with error (commanded vs delivered), evaporation and the edge effect, growth in an incubator, a vertical-read OD750 plate reader (`scripts/plate_demo.py`) |
| `algae_sim/lab/` | The robot (optional extra, PyLabRobot): a STARlet deck, recipes compiled into 8-channel steps, a preflight for tips and dead volume, commanded volumes booked by PyLabRobot and delivered ones in the plate, and a PyLabRobot plate-reader backend (`scripts/lab_demo.py`), and `screen.py`: robot, incubator and reader as one device that builds each plate in one pass |
| `algae_sim/autolab/plate.py`, `plate_campaign.py` | The plate screen as an AutoLab culture controller (wells as reactors, nutrients as setpoints, dosed nutrient as a declared resource metric, the well map in every acknowledgement) and the campaign runner (`scripts/screen_demo.py`) |
| `algae_sim/sila/` | SiLA 2 front door (optional extra): Feature definitions in `features/`, code generated from them in `generated/` (`scripts/generate_sila.sh`), implementations in `server.py` |
| `algae_sim/pipeline/` | Data pipeline: parse/validate, raw + clean stores, ingest endpoint, uploader, per-hold analysis |
| `algae_sim/azure/` | Azure version (optional extra): raw batches to Blob Storage, clean rows to Data Explorer, dedupe views and KQL report |
| `algae_sim/autolab/` | AutoLab adapters: in-process (`controller.py`), over the network (`remote.py`), OD probe (`sensor.py`); campaign charts (`plot_campaign.py`); the optimiser benchmark (`benchmark.py`); an earlier database-free optimiser loop (`campaign.py`) |
| `configs/` | Culture campaign and installation policy |
| `docs/` | [Architecture](docs/architecture.md), [model](docs/model.md), [optimiser benchmark](docs/benchmark.md), [validation against real data](docs/validation.md), [data pipeline plan](docs/data-pipeline.md), [progress and decisions](docs/progress.md) |

## Roadmap

1. ✅ Reactor simulator: thermal, growth, sensors, controller, faults, reproducible run records.
2. ✅ AutoLab read-only sensor adapter and optimiser loop.
3. ✅ AutoLab stage-6 culture controller: replicates, telemetry, QC, contamination screens, evidence ledger. Migrated to culture contract v2 (named variables, pH held by CO2 dosing, CO2 metered).
4. ✅ The reactor as its own device process: an HTTP device service with persisted state; AutoLab survives a crash mid-culture and resumes the hold.
5. ✅ Data pipeline: capture → move → parse → store → analyse, locally and on Azure (Blob Storage + Data Explorer, £0 on the free tier); the cloud report matches the local one for all 45 holds ([details](docs/data-pipeline.md)).
6. ✅ SiLA 2 server for the reactor bank over TLS, alongside the HTTP API on the same device ([details](docs/architecture.md#sila-2-front-door-roadmap-item-6)).
7. ⏳ Microplate medium screen with a simulated liquid handler ([plan](docs/plans/liquid-handling.md)): nutrient model (illustrative; its [pre-registered check](docs/validation-nutrients.md) fails the nitrogen response), the simulated plate, the PyLabRobot robot and AutoLab driving the screen are done; a live dashboard is deferred.

The code was written by AI coding agents under my direction; I designed the system, set the requirements, and reviewed and tested every change. Working agreement for contributors and AI assistants: [AGENTS.md](AGENTS.md).
