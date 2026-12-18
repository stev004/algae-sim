# Architecture

[Project overview](../README.md) · [Working agreement](../AGENTS.md) · [Model](model.md) · [Data pipeline](data-pipeline.md) · [Progress](progress.md)

```text
 AutoLab (separate repo, installed as a pinned dependency)
 ┌──────────────────────────────────────────────────────────┐
 │ OptunaStrategy.ask() ──▶ proposal {temperature, light, pH}│
 │        ▲                                                  │
 │ tell(observation | QC_FAILED)                             │
 └────────┼─────────────────────────────┬────────────────────┘
          │                             │ conditions only, never device commands
 algae_sim/autolab/campaign.py          ▼
   QC + analysis ◀── RawSensorMeasurement ◀── ReactorODSensor (ReadOnlySensor)
          ▲              (calibrated, mock-flagged evidence)        │ reads
          │ energy, trips, measured temps                           ▼
 algae_sim (standard library only) — the "device"
   true state ─▶ TemperatureSensor ─▶ HysteresisController ─▶ Heater ──▶ true state
   (hidden)  └──▶ PhSensor ─────────▶ PhController ─────────▶ CO2 valve ┘
                   noise/dropouts       fail-safe, trips         may stick
          └──▶ OpticalDensitySensor ─▶ capture log ─▶ data pipeline (local, or Azure)
```

## Boundaries

- **Truth vs measurement.** Only the simulator reads true temperature and biomass. Controllers, QC and AutoLab see sensor readings. Telemetry keeps truth in a separate `simulator_truth` block for testing.
- **Proposal vs control.** AutoLab proposes conditions. The reactor's controller owns the heater and enforces its own limits, so it would keep running safely if AutoLab or the cloud disappeared.
- **Measurement seam.** The adapter implements AutoLab's `ReadOnlySensor` (open → self-test → read, with calibration checks) and is found through the `autonomous_lab.sensor_adapters` entry point. AutoLab needs no code changes. Evidence is flagged `is_mock=True` because no hardware ran.
- **QC before learning.** A batch whose measured temperature drifted from the setpoint, tripped protection, or saturated the OD sensor is reported as `QC_FAILED` and never becomes an optimiser observation.

## Full AutoLab culture campaigns (stage 6, culture contract v2)

`algae_sim/autolab/controller.py` implements AutoLab's `CultureEnvironmentController`. It's registered as `algae-sim-reactor` in the `autonomous_lab.culture_controllers` entry-point group and also provides `IntegratedCultureSensor`. AutoLab owns the experiment: it proposes, compiles and validates, issues a receipt, sends one `SetpointCommand`, then sleeps on its clock while polling telemetry and OD750 readings. It always requests safe state at the end, runs eight culture QC checks, and persists everything.

The adapter owns the device:
- Its manifest declares the **controlled variables** with units, ranges, resolution and whether each is measured: `temperature` 20–36 °C (no cooling), `light_intensity` 0–500 µmol/m²/s, `ph` 6.0–9.0. It also declares **protection limits** (39 °C; pH 5.5 and 9.8) and metered **resources** (`energy` in kWh, `co2` in g). AutoLab reads these rather than assuming them. The table lives once, in `device/core.py`.
- A command must name exactly those variables: unknown ones are refused (`unknown_variable`), and so are missing ones (`missing_variable`), because the device has nothing to hold a missing one at. It re-checks every range itself.
- Each accepted command starts a fresh batch, simulating re-inoculation.
- Telemetry reports `applied`, `measured` (temperature and pH; `None` is a probe dropout) and `consumption` (cumulative since the command) dicts, plus trips and faults. Trip faults name the limit: `over_temperature_trip`, `over_temperature_cutout_trip`, `ph_low_trip`, `ph_high_trip`; an expired hold adds `hold_expired`. It never reports true state.
- **Device rules (firmware, `device/core.py`):**
  - each hold has an **owner**, the client's controller ID or `settings.owner`; another owner can't replace it until it ends or is released;
  - anyone may request **safe state**, but only the owner restarts the reactor;
  - a reused `command_id` must repeat the *same* request, or it's refused (`command_id_reused`);
  - the over-temperature trip and the independent **hardware cutout** (40 °C, sensing the vessel, not the probe) latch. The reactor then refuses new holds (`protection_latched`) until an operator calls `POST /v1/reactors/<id>/release`. pH trips latch for the rest of the hold;
  - a **watchdog** ends every hold at `MAX_HOLD_H` (96 h) by entering safe state.
- Safe state turns the heater and lights off and shuts off the CO₂; pH keeps reporting.

**Parallel batches (AutoLab stage 8).** With `optimization.batch_size: k`, AutoLab splits `reactor_ids` into k consecutive groups and runs k conditions at once, one per group, under a shared barrier clock. The adapters need no change, because AutoLab serialises calls to the controller and the sensor. The benchmark's batch arm uses 9 reactors (`reactor_ids` set in both `culture_design` and the controller settings).

**Replicates and faults.** AutoLab sends one setpoint command per replicate reactor (three by default). Each reactor counts its own holds, and its seed comes from the device seed, the reactor ID and that reactor's hold number, so replicates differ realistically but repeatably, and identical campaigns are byte-for-byte reproducible. `heater_faults`, `culture_crashes` and `co2_valve_faults` in `settings` map reactor → hold numbers, so a fault can hit exactly one replicate of one experiment.

**Resume.** Telemetry reports `active_command_id` (cleared at safe state). The simulated reactors live inside the AutoLab process, so if AutoLab restarts they're gone. A resume then finds no matching command and AutoLab safely ends the hold as `hold_interrupted`. That's the correct, conservative outcome; persisting the simulated device between processes would be needed to show a successful resume.

**Clock coupling.** Before answering any call, the adapter steps the reactor forward to AutoLab's `clock.now()`. With `execution.clock: simulated`, AutoLab's `SteppedClock` jumps ahead, so a 36-hour hold costs a fraction of a second. The manifest declares `is_simulated: true`, which AutoLab requires before it will use a simulated clock. The batch seed comes from the reactor and its hold number, so a resumed campaign recreates the same culture.

`campaign.py` is the earlier, database-free loop. It's kept as a quick demo of the optimiser alone.

## The reactor as a separate device (roadmap item 4)

```text
AutoLab process                           device process (python -m algae_sim device serve)
  culture runner                            DeviceService: clock, persistence, HTTP/JSON
   └ algae-sim-device adapter ──HTTP──▶       └ DeviceCore firmware: reactors, limits,
     (autolab/remote.py)                         idempotent commands, safe state, OD probe
```

The same `DeviceCore` firmware runs in-process (`algae-sim-reactor`) or behind the service (`algae-sim-device`), so both adapters behave identically.

**Time.** The device has its own clock.
- *Lockstep* (`--speed 0`): the adapter advances the device to AutoLab's simulated clock; fast and deterministic, used by tests.
- *Paced* (`--speed N`): the device runs at N × real time and can't be pushed. If AutoLab's clock is ahead, the adapter waits for the device; if the device is ahead, the adapter moves AutoLab's simulated clock forward to match.

Every reading and telemetry sample is stamped with device time.

**Failures.**
- *Unreachable* (connection refused): nothing was sent, so the error is retry-safe.
- *No reply* after sending: the adapter resends the same `command_id`. The device returns its original acknowledgement without applying the command again.
- *Persistent silence*: the adapter raises an ambiguous `ControllerError`, which AutoLab never retries and handles by going to safe state.
- An unconfirmed safe state is always reported as ambiguous.

**Persistence and resume.** The service pickles its firmware state after every command and about once a second, written atomically. The state carries a version; a file from older firmware is refused with a clear message rather than misread. Restarting the service resumes from the saved state. If AutoLab crashes, the device keeps holding. On restart, AutoLab reads `active_command_id` from each reactor, confirms the hold, and continues the schedule. Readings whose windows passed during the outage are recorded as missing, and QC judges whether enough of the hold was observed.

**Cost of realism.** Over HTTP an experiment takes about 1 s in lockstep, against about 0.5 s in-process. At high paced speeds, a few real seconds of AutoLab restart become hours of culture time, so the resume demo relaxes telemetry coverage to 75% and reports the gap it actually saw. The service listens on 127.0.0.1 with no authentication: it's for one local machine.

## SiLA 2 front door (roadmap item 6)

```text
SiLA 2 client ──gRPC──▶ ReactorBankServer (algae_sim/sila/server.py)  ┐
                          CultureControl · ReactorSafety · ReactorMonitoring │ same process
AutoLab adapter ──HTTP──▶ HTTP handler (device/service.py)               │
                                    └──▶ DeviceService.handle ──▶ DeviceCore ┘
```

`device serve --sila-port N` adds a SiLA 2 server to the device process. Both front doors call `DeviceService.handle`, so ownership, command-ID dedupe, latched trips, persistence and the capture log are the device's own; SiLA only translates.

**Features** (hand-written XML in `algae_sim/sila/features/`, Python generated by `sila2-codegen` 0.14.0 via `scripts/generate_sila.sh`; a test fails if the two drift):
- *CultureControl*: `ReactorIds`; `ApplySetpoints` (start a hold; `Duplicate` says a resent command ID started nothing new); `RunCulture`, an observable command that starts a hold, streams elapsed hours, then reads OD, makes the reactor safe and returns OD, energy, CO2 and faults. In lockstep it moves device time itself; in paced mode it waits. A resent `RunCulture` with the same command ID rejoins the running hold; its duration is part of the device command (the optional `plan` field, which the device fingerprints but doesn't act on), so a resend with a different duration is `CommandIdReused`. The final check, OD read and safe state run under the device lock, so a run can't finalise a hold that replaced it.
- *ReactorSafety*: `EnterSafeState` (anyone), `Release` (operator).
- *ReactorMonitoring*: `GetTelemetry`, `ReadOd750`, `DeviceTime`, and the observable `BankStatus` (every reactor's state, owner and progress, about once a second).

**Errors.** A refusal is a normal answer over HTTP (`accepted: false` with a code); in SiLA it becomes a Defined Execution Error named after the code (`ReactorOwned`, `ProtectionLatched`, `SetpointOutOfRange`, `CommandIdReused`, `UnknownReactor`, `NoCulture`, `HoldInterrupted`). A run is `HoldInterrupted` if someone makes the reactor safe, releases it, replaces the hold, or a protection trip latches.

**Choices.**
- *A second front door, not a gateway to the HTTP service:* one hop fewer and no second set of failure modes. On real hardware the SiLA server would sit on the instrument PC in the same way.
- *Owner as a parameter, not SiLA's LockController:* LockController locks the whole server for one client. This bank is shared one reactor at a time (two experiments on two reactors at once is normal), so a server-wide lock is the wrong granularity. The per-reactor owner is the device's existing rule, kept exact.
- *TLS by default, with credentials that persist:* the SDK can generate a self-signed certificate, but a new one at every start, which would make every client re-trust the server after each restart. `sila/tls.py` makes the key, certificate and server UUID once and keeps them (key readable by its owner only). `--sila-cert`/`--sila-key` take a lab's own; `--sila-insecure` is for development.
- *Units in descriptions, not constrained types:* the device already validates ranges and names the variable in its error.

**Limits.** No authentication: TLS proves which server a client is talking to, not who the client is, so the device still listens on loopback unless `--allow-remote`, and SiLA discovery stays off. The self-signed certificate lasts 364 days. The Feature definitions are Draft maturity and haven't been checked by another SiLA implementation.

## The plate screen's robot (roadmap item 7, slice 3)

```text
recipes ─▶ compile_protocol ─▶ preflight (setup sheet) ─▶ Robot.run on PyLabRobot's simulator
                                 tips, trough + dead         │ each step: pick up, aspirate,
                                 volume, tip range, well     │ dispense (mix), discard
                                                             ├▶ PyLabRobot trackers: commanded µL
                                                             └▶ algae_sim.plate.Plate: delivered µL
PyLabRobot PlateReader ─▶ AlgaeSimPlateReaderBackend ─▶ algae_sim.plate.PlateReader ─▶ the truth plate
```

`algae_sim/lab/` (optional `lab` extra, PyLabRobot 0.2.2; the only place PyLabRobot is imported):
- **Deck** (`deck.py`): a STARlet with a tip carrier (up to 5 racks of 300 µL tips), a trough carrier (4 × 200 mL: medium, nutrient stocks, inoculum), a plate carrier with a Corning 360 µL flat-bottom plate, and a plate reader. All labware are PyLabRobot's catalogue definitions.
- **Protocol** (`protocol.py`, plain Python): one step per stock per column, channel *i* serving row *i*; stocks in mixing order (inoculum last); tips reused across columns for stocks dispensed into cell-free wells, fresh per column for the inoculum, which is mixed in. **Preflight** checks the setup sheet before anything moves (tips; each trough's draw *plus* its dead volume; 1–300 µL per dispense; well capacity) and lists every problem at once. The robot also refuses a plate whose wells its books say are used.
- **Two sets of books.** PyLabRobot's trackers hold what the robot believes (commanded volumes, empty tip spots). After each successful dispense the same commanded volume goes through `Plate.dispense`, whose pipetting error decides what arrives; `Plate.log` keeps both numbers.
- **Run-time errors are PyLabRobot's own.** A rack emptier than the setup sheet says fails at pick-up with `NoTipError`; a trough lower than declared fails at aspiration with `TooLittleLiquidError`. They aren't wrapped; a note names the step, and wells already built stay built.
- **Reader backend** (`reader.py`): implements PyLabRobot's `PlateReaderBackend` by reading the truth plate through algae-sim's vertical-read model. OD750 only; other wavelengths, luminescence and fluorescence are refused rather than faked.

**Limits.** A simulator: no collision checking beyond PyLabRobot's, no liquid classes, no robot time. Troughs are tracked as commanded only (pipetting error isn't taken out of them). The incubator isn't on the deck: after building, the plate moves to the reader and grows there. PyLabRobot's tip and volume tracking are process-wide switches, which `build_deck` turns on. Dead volume (5 mL per trough), the 1 µL minimum and the pipetting error are illustrative.

## AutoLab drives the plate screen (roadmap item 7, slice 4)

```text
AutoLab (culture contract v2, unchanged)          algae-sim
  round of 24 proposals ──▶ 96 SetpointCommands ─▶ autolab/plate.py ─▶ lab/screen.py: PlateScreen
  (4 replicate "reactors" each)                    (adapter)            queue ─▶ one build ─▶ incubate
  ◀── acknowledgements: applied mg/L + plate, well, volumes ◀───────────┘        │
  ◀── telemetry: dosed µg N and P (commanded) + device fault codes ◀─────────────┤
  ◀── OD750 through the read-only sensor contract ◀── plate reader ◀─────────────┘
```

- **Wells are reactors.** The 96 slots are AutoLab's `reactor_ids`; `batch_size: 24` splits them into 24 groups of 4, so a round is one plate and a recipe's replicates are 4 wells. Nitrate and phosphate (mg N/L, mg P/L in the finished well) are untracked controlled variables.
- **The device owns the build** (`lab/screen.py`, no AutoLab imports). Commands queue; each is checked against the setup sheet together with everything already queued, and refused if the deck can't serve it. The robot builds once: 5 s after the last slot is filled, or, for a plate that never fills, after 10 minutes with no new command. In AutoLab's simulated time both fall after the whole round has sent its setpoints and before the clock moves. The 5 s is there because AutoLab measures nutrient use from a first telemetry read at the start of the hold, which must still see zero. A built plate takes no more wells; when every well is finished the plate is discarded and the next command starts a new one.
- **Applied is what the robot can pipette.** A requested concentration is snapped to whole 1 µL steps of stock (5 mg N/L, 0.5 mg P/L); the acknowledgement reports that, with the plate number, physical well and commanded volumes in its `metadata`.
- **Layout.** `randomised` draws a new slot-to-well map per plate; `fixed` keeps slot order. The map is in every acknowledgement and in the device log.
- **Nutrient cost.** The device counts the nitrogen and phosphorus it *commanded* into each well and declares them as resource metrics (`nitrogen_ug`, `phosphorus_ug`; AutoLab ADR 0006). The counters read zero until the build, because AutoLab takes resource use as last telemetry minus first.
- **t = 0 read.** The device reads the plate after the build and raises `inoculum_out_of_range` for a well outside the expected inoculum OD; the campaign lists that code as a QC failure. AutoLab's own optional t = 0 reading can't be served: it is taken per experiment, while the rest of the round is still queuing, so the plate isn't built yet.

**Limits.** Robot time and the deck reload between plates aren't modelled (the reload is only logged). The plate grows on the reader. A part-filled plate waits 10 minutes for more commands, so it starts growing that much after its hold begins; a client slower than 10 minutes between commands would still split a plate. Wells are 100 µL so that a full plate stays under the reader's 3.5 ceiling for 72 h.

## The data pipeline (roadmap item 5, local version)

```text
device service ─▶ capture log ─▶ uploader ─HTTP─▶ ingest ─▶ raw batches + SQLite ─▶ report
```

With `--capture DIR` the device records what it measured: environment samples every 10 device-minutes, an extra sample the moment a protection trip fires, and every OD reading. It writes them as numbered messages to an append-only log. The uploader is a separate process that ships the log to the ingest endpoint, which validates, deduplicates and stores it. The analysis step summarises each culture hold from the stored data alone. Its flags agree with AutoLab's QC in the demo, which checks the data path end to end.

Boundaries:
- Capture never affects control or what AutoLab sees: the OD readings are identical with capture on or off (tested).
- Each stage can be down independently. The log buffers while the uploader or ingest is down, and the cursor and dedupe keys make resends harmless.
- Simulator truth is dropped at parse, so analysis sees only what a real device could report.

Details, and the Azure version (Blob Storage + Data Explorer), are in [data-pipeline.md](data-pipeline.md). The end-to-end story is in the [case study](case-study.md).
