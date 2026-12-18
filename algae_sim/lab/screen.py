"""The plate screen as one device: robot, incubator and reader behind well "slots".

This is the plate's counterpart of the reactor firmware (``algae_sim.device.core``).
A client asks for a nitrate and a phosphate level in a *slot*; the device decides
which physical well that is, has the robot build it, incubates the plate and
reads it. It knows nothing about AutoLab: ``algae_sim.autolab.plate`` translates.

Rules the device enforces itself, with no client connected:

* **A plate is built once, in one pass.** Commands queue. An 8-channel head fills
  a plate column by column, so building well by well as commands arrive would
  waste tips and isn't how a plate is made. The robot starts when it knows the
  plate is complete: ``full_plate_settle_s`` after the last slot is filled. A
  part-filled plate can't be known to be complete, so it waits for a long quiet
  period instead (``build_delay_s`` with no new command). Until the build, a
  queued well holds no liquid and its dosing counters read zero.
* **Why a full plate still waits a few seconds.** A client that measures nutrient
  use as "counter at the end minus counter at the start of the hold" (AutoLab
  does) must be able to read zero first. Building the instant the last command
  lands would beat that first read for the wells queued last.
* **Preflight at the door.** Each command is checked against the setup sheet
  together with everything already queued (tips, stock volumes with dead volume,
  pipettable volumes). A command the deck can't serve is refused, not queued.
* **Applied is what the robot can pipette.** A requested concentration is snapped
  to whole pipetting steps; the acknowledgement reports the concentration the
  commanded volumes give. What the pipette then *delivers* is the plate's
  hidden truth, and no client sees it.
* **Wells are single-use; a plate is too.** A slot takes one command per plate.
  Once every commanded well is finished the plate is discarded, and the next
  command starts a new plate on a freshly loaded deck (the operator reload isn't
  modelled, only logged).
* **The layout is the device's, and it's on record.** ``randomised`` draws a new
  slot-to-well map for every plate, so a condition's replicates don't sit side by
  side on the edge; ``fixed`` keeps slot order, for comparison. The map is in
  every acknowledgement and in ``log``.
* **A t = 0 read after the build.** The device reads the plate once it's built and
  raises ``inoculum_out_of_range`` on a well outside the expected inoculum OD
  (a missed aspiration shows up here).

The robot's own time isn't modelled: the build is stamped at the moment it
starts. Pipetting error, dead volumes and plate effects are illustrative
(docs/model.md, "Microplate").
"""

from __future__ import annotations

import contextlib
import hashlib
import io
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from algae_sim.lab.protocol import (
    DeckSetup,
    PreflightError,
    Protocol,
    Recipe,
    Source,
    compile_protocol,
    preflight,
)
from algae_sim.lab.robot import Robot
from algae_sim.plate import (
    WELLS,
    Incubator,
    Plate,
    PlateFaults,
    PlateReader,
    PlateSettings,
    Stock,
    randomised_layout,
)

ORDER = ("medium", "nitrate", "phosphate", "inoculum")
LAYOUTS = ("randomised", "fixed")
NITRATE = "nitrate"
PHOSPHATE = "phosphate"
CONCENTRATION_UNIT = "milligram / liter"
MASS_UNIT = "microgram"


class ScreenError(ValueError):
    """Bad settings, or a request the device can't make sense of."""


@dataclass(frozen=True, slots=True)
class ScreenSettings:
    """What the screen is loaded with and how it lays out a plate. Illustrative values."""

    slots: int = 96
    layout: str = "randomised"
    seed: int = 0
    # 100 uL wells: a full plate of well-fed cultures stays under the reader's 3.5
    # ceiling for three days. At 200 uL (twice the light path) they saturate by day 2.
    well_volume_ul: float = 100.0
    inoculum_ul: float = 10.0
    pipetting_step_ul: float = 1.0  # nutrient volumes are whole multiples of this
    nitrate_stock_mg_l: float = 500.0  # as nitrogen: one step is 5 mg N/L in the well
    phosphate_stock_mg_l: float = 50.0  # as phosphorus: one step is 0.5 mg P/L
    inoculum_g_l: float = 1.0
    maximum_nitrate_mg_l: float = 200.0
    maximum_phosphate_mg_l: float = 10.0
    medium_loaded_ul: float = 40_000.0
    nitrate_loaded_ul: float = 10_000.0
    phosphate_loaded_ul: float = 10_000.0
    inoculum_loaded_ul: float = 10_000.0
    tip_racks: int = 2
    temperature_c: float = 28.0
    light_umol_m2_s: float = 150.0
    # When the robot starts: soon after the last slot is filled, or, for a plate that
    # never fills, after this long with no new command (see the module docstring).
    full_plate_settle_s: float = 5.0
    build_delay_s: float = 600.0
    maximum_hold_h: float = 168.0
    # Accepted OD750 at the device's own t = 0 read (raw, vertical path).
    inoculum_od_minimum: float = 0.08
    inoculum_od_maximum: float = 0.22
    # Fault injection, by plate number (1-based) and slot.
    missed_aspirations: Mapping[int, tuple[str, ...]] = field(default_factory=dict)
    contaminated: Mapping[int, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 1 <= self.slots <= len(WELLS):
            raise ScreenError(f"slots must be 1 to {len(WELLS)}")
        if self.layout not in LAYOUTS:
            raise ScreenError(f"layout must be one of {LAYOUTS}")
        if self.pipetting_step_ul <= 0:
            raise ScreenError("pipetting step must be positive")
        if not 0 <= self.full_plate_settle_s <= self.build_delay_s:
            raise ScreenError("need 0 <= full_plate_settle_s <= build_delay_s")
        fullest = (self.inoculum_ul + self._volume_ul(self.maximum_nitrate_mg_l, NITRATE)
                   + self._volume_ul(self.maximum_phosphate_mg_l, PHOSPHATE))
        if fullest >= self.well_volume_ul:
            raise ScreenError("the highest doses leave no room for medium in the well")
        unknown = {s for group in (*self.missed_aspirations.values(), *self.contaminated.values())
                   for s in group} - set(self.slot_ids)
        if unknown:
            raise ScreenError(f"faults name unknown slots: {sorted(unknown)}")

    @classmethod
    def from_mapping(cls, raw: Mapping[str, object]) -> ScreenSettings:
        """Build from adapter settings (YAML). Unknown keys are refused, not ignored."""
        known = set(cls.__dataclass_fields__)
        unknown = set(raw) - known
        if unknown:
            raise ScreenError(f"unknown plate screen settings: {sorted(unknown)}")
        values: dict[str, Any] = dict(raw)
        for key in ("missed_aspirations", "contaminated"):
            if key in values:
                try:
                    values[key] = {int(plate): tuple(slots)
                                   for plate, slots in dict(values[key]).items()}
                except (TypeError, ValueError) as exc:
                    raise ScreenError(f"{key} must map plate numbers to slot lists") from exc
        try:
            return cls(**values)
        except TypeError as exc:
            raise ScreenError(str(exc)) from exc

    @property
    def slot_ids(self) -> tuple[str, ...]:
        return tuple(f"slot-{i:02d}" for i in range(1, self.slots + 1))

    def stock_mg_l(self, variable: str) -> float:
        return self.nitrate_stock_mg_l if variable == NITRATE else self.phosphate_stock_mg_l

    def maximum_mg_l(self, variable: str) -> float:
        return self.maximum_nitrate_mg_l if variable == NITRATE else self.maximum_phosphate_mg_l

    def resolution_mg_l(self, variable: str) -> float:
        """The concentration one pipetting step of stock adds to a full well."""
        return self.pipetting_step_ul * self.stock_mg_l(variable) / self.well_volume_ul

    def _volume_ul(self, mg_l: float, variable: str) -> float:
        """Stock volume for a concentration, snapped to whole pipetting steps."""
        exact = mg_l * self.well_volume_ul / self.stock_mg_l(variable)
        return round(exact / self.pipetting_step_ul) * self.pipetting_step_ul

    def recipe(self, well: str, nitrate_mg_l: float, phosphate_mg_l: float) -> Recipe:
        n_ul = self._volume_ul(nitrate_mg_l, NITRATE)
        p_ul = self._volume_ul(phosphate_mg_l, PHOSPHATE)
        return Recipe(well, {
            "medium": self.well_volume_ul - self.inoculum_ul - n_ul - p_ul,
            "nitrate": n_ul,
            "phosphate": p_ul,
            "inoculum": self.inoculum_ul,
        })

    def deck(self) -> DeckSetup:
        return DeckSetup(
            sources=(
                Source(Stock("medium"), self.medium_loaded_ul),
                Source(Stock("nitrate", nitrogen_mg_l=self.nitrate_stock_mg_l),
                       self.nitrate_loaded_ul),
                Source(Stock("phosphate", phosphorus_mg_l=self.phosphate_stock_mg_l),
                       self.phosphate_loaded_ul),
                Source(Stock("inoculum", biomass_g_l=self.inoculum_g_l),
                       self.inoculum_loaded_ul),
            ),
            tip_racks=self.tip_racks,
        )


@dataclass(frozen=True, slots=True)
class Ack:
    """The device's answer to one command. ``applied`` is what the robot will pipette."""

    slot: str
    command_id: str
    accepted: bool
    at: datetime
    applied: dict[str, float] | None = None  # mg/L, from the commanded volumes
    plate: int | None = None
    well: str | None = None
    volumes_ul: dict[str, float] | None = None
    rejection_code: str | None = None
    rejection_message: str | None = None


@dataclass(frozen=True, slots=True)
class Reading:
    od750: float
    saturated: bool
    at: datetime
    plate: int
    well: str
    elapsed_h: float


@dataclass(frozen=True, slots=True)
class Telemetry:
    slot: str
    at: datetime
    applied: dict[str, float]  # mg/L; empty for an idle slot
    dosed_ug: dict[str, float]  # commanded mass in the well so far (the robot's books)
    faults: tuple[str, ...]
    command_id: str | None


@dataclass(slots=True)
class _Well:
    slot: str
    well: str
    command_id: str
    recipe: Recipe
    applied: dict[str, float]
    faults: list[str] = field(default_factory=list)
    finished: bool = False


@dataclass(slots=True)
class _PlateRun:
    number: int
    well_map: dict[str, str]
    wells: dict[str, _Well] = field(default_factory=dict)
    last_command_at: datetime | None = None
    built_at: datetime | None = None
    now: datetime | None = None  # how far the incubator has been advanced
    truth: Plate | None = None
    robot: Robot | None = None
    protocol: Protocol | None = None
    reads: dict[str, float | None] = field(default_factory=dict)
    reads_at: datetime | None = None
    build_failed: str | None = None

    @property
    def built(self) -> bool:
        return self.built_at is not None

    @property
    def done(self) -> bool:
        return bool(self.wells) and all(w.finished for w in self.wells.values())


def _seed(*parts: object) -> int:
    text = ":".join(str(p) for p in parts)
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


class PlateScreen:
    """One robot, one incubator, one reader; plates one after another."""

    def __init__(self, settings: ScreenSettings | None = None) -> None:
        self.settings = settings or ScreenSettings()
        self._setup = self.settings.deck()
        self._current: _PlateRun | None = None
        self._plates_started = 0
        #: Everything the device did, in order: plates started (with their well
        #: maps), builds, t = 0 reads, faults, plates finished. Plain dicts.
        self.log: list[dict[str, Any]] = []
        #: Finished and current plates, for tests and demos that inspect the hidden
        #: truth. Nothing on the client side of the device reads this.
        self.plates: list[_PlateRun] = []

    # -- description ---------------------------------------------------------------

    def manifest(self) -> dict[str, Any]:
        s = self.settings
        return {
            "device_type": "simulated_plate_screen",
            "firmware_version": "sim",
            "slots": list(s.slot_ids),
            "controlled_variables": {
                name: {
                    "unit": CONCENTRATION_UNIT,
                    "minimum": 0.0,
                    "maximum": s.maximum_mg_l(name),
                    "resolution": s.resolution_mg_l(name),
                    "tracked": False,
                }
                for name in (NITRATE, PHOSPHATE)
            },
            "resources": {NITRATE: MASS_UNIT, PHOSPHATE: MASS_UNIT},
            "maximum_hold_h": s.maximum_hold_h,
            "layout": s.layout,
            "seed": s.seed,
            "is_simulated": True,
        }

    # -- commands ------------------------------------------------------------------

    def queue(self, slot: str, command_id: str, setpoints: Mapping[str, float],
              now: datetime) -> Ack:
        """Accept a well into the current plate's build, or say why not."""

        def refuse(code: str, message: str) -> Ack:
            return Ack(slot=slot, command_id=command_id, accepted=False, at=now,
                       rejection_code=code, rejection_message=message)

        s = self.settings
        if slot not in s.slot_ids:
            return refuse("unknown_slot", f"no slot {slot!r}")
        if set(setpoints) != {NITRATE, PHOSPHATE}:
            return refuse("unknown_variable", f"a well needs exactly {NITRATE} and "
                                              f"{PHOSPHATE}, got {sorted(setpoints)}")
        for name, value in setpoints.items():
            if not 0 <= value <= s.maximum_mg_l(name):
                return refuse("setpoint_out_of_range",
                              f"{name} {value:g} mg/L is outside 0 to {s.maximum_mg_l(name):g}")
        plate = self._plate_for_command()
        if plate.built:
            return refuse("plate_already_built",
                          f"plate {plate.number} is built and incubating; it takes no more wells")
        if slot in plate.wells:
            return refuse("slot_in_use", f"{slot} already has a well on plate {plate.number}")

        well = plate.well_map[slot]
        recipe = s.recipe(well, setpoints[NITRATE], setpoints[PHOSPHATE])
        try:
            preflight(compile_protocol([*(w.recipe for w in plate.wells.values()), recipe], ORDER),
                      self._setup)
        except PreflightError as error:
            return refuse("preflight_failed", "; ".join(error.problems))
        applied = {name: recipe.volumes_ul[name] * s.stock_mg_l(name) / s.well_volume_ul
                   for name in (NITRATE, PHOSPHATE)}
        plate.wells[slot] = _Well(slot=slot, well=well, command_id=command_id, recipe=recipe,
                                  applied=applied)
        plate.last_command_at = now
        return Ack(slot=slot, command_id=command_id, accepted=True, at=now, applied=applied,
                   plate=plate.number, well=well, volumes_ul=dict(recipe.volumes_ul))

    def _plate_for_command(self) -> _PlateRun:
        if self._current is None or self._current.done:
            self._plates_started += 1
            number = self._plates_started
            s = self.settings
            well_map = (randomised_layout(list(s.slot_ids), seed=f"{s.seed}:plate-{number}")
                        if s.layout == "randomised"
                        else dict(zip(s.slot_ids, WELLS, strict=False)))
            self._current = _PlateRun(number=number, well_map=well_map)
            self.plates.append(self._current)
            self.log.append({"event": "plate_started", "plate": number, "layout": s.layout,
                             "well_map": dict(well_map)})
        return self._current

    async def finish(self, slot: str, reason: str, now: datetime) -> bool:
        """End a well's hold. Returns whether the slot held a well. Always safe."""
        plate = self._current
        if plate is None or slot not in plate.wells or plate.wells[slot].finished:
            return False
        plate.wells[slot].finished = True
        if plate.done:
            if plate.robot is not None and plate.built:
                with contextlib.redirect_stdout(io.StringIO()):
                    await plate.robot.stop()
            self.log.append({"event": "plate_finished", "plate": plate.number, "at": now,
                             "reason": reason, "built": plate.built})
        return True

    # -- time ----------------------------------------------------------------------

    async def advance_to(self, now: datetime) -> None:
        """Let the device catch up to ``now``: build if the queue has settled, then incubate."""
        plate = self._current
        if plate is None or plate.done or plate.last_command_at is None:
            return
        if not plate.built and plate.build_failed is None:
            s = self.settings
            full = len(plate.wells) == s.slots
            wait_s = s.full_plate_settle_s if full else s.build_delay_s
            due = plate.last_command_at + timedelta(seconds=wait_s)
            if now < due:
                return
            await self._build(plate, due)
        if plate.truth is not None and plate.now is not None and now > plate.now:
            plate.truth.advance((now - plate.now).total_seconds() / 3600)
            plate.now = now

    async def _build(self, plate: _PlateRun, at: datetime) -> None:
        s = self.settings
        slot_wells = {slot: plate.well_map[slot] for slot in plate.wells}
        faults = PlateFaults(
            missed_aspiration=frozenset(
                plate.well_map[slot] for slot in s.missed_aspirations.get(plate.number, ())),
            contaminated=frozenset(
                plate.well_map[slot] for slot in s.contaminated.get(plate.number, ())),
        )
        truth = Plate(PlateSettings(seed=_seed(s.seed, "plate", plate.number), faults=faults),
                      Incubator(temperature_c=s.temperature_c, light_umol_m2_s=s.light_umol_m2_s))
        reader = PlateReader()
        reader.rng.seed(_seed(s.seed, "reader", plate.number))
        robot = Robot(self._setup, truth, reader_model=reader)
        protocol = compile_protocol([w.recipe for w in plate.wells.values()], ORDER)
        plate.truth, plate.robot, plate.protocol = truth, robot, protocol
        chatter = io.StringIO()  # PyLabRobot's simulator prints every movement
        try:
            with contextlib.redirect_stdout(chatter):
                await robot.start()
                await robot.run(protocol)
                await robot.move_plate_to_reader()
        except Exception as error:  # the deck differs from the setup sheet
            plate.build_failed = f"{type(error).__name__}: {error}"
            for well in plate.wells.values():
                well.faults.append("build_failed")
            self.log.append({"event": "build_failed", "plate": plate.number, "at": at,
                             "error": plate.build_failed})
            return
        plate.built_at = plate.now = at
        self.log.append({"event": "plate_built", "plate": plate.number, "at": at,
                         "wells": len(plate.wells), "steps": len(protocol.steps),
                         "tips": robot.tips_used})
        reads = await self._read_plate(plate)
        out_of_range = []
        for slot, well in slot_wells.items():
            od = reads[well]
            if od is None or not s.inoculum_od_minimum <= od <= s.inoculum_od_maximum:
                plate.wells[slot].faults.append("inoculum_out_of_range")
                out_of_range.append(slot)
        self.log.append({"event": "inoculation_read", "plate": plate.number, "at": at,
                         "od750": {slot: reads[well] for slot, well in slot_wells.items()},
                         "out_of_range": out_of_range})

    async def _read_plate(self, plate: _PlateRun) -> dict[str, float | None]:
        """One whole-plate read per moment: every well asked for at that time shares it."""
        assert plate.robot is not None
        if plate.reads_at != plate.now:
            with contextlib.redirect_stdout(io.StringIO()):
                plate.reads = await plate.robot.read_od()
            plate.reads_at = plate.now
        return plate.reads

    # -- what a client can see -----------------------------------------------------

    async def read_od(self, slot: str, now: datetime) -> Reading | None:
        """OD750 of a slot's well, or None if there's nothing to read there."""
        await self.advance_to(now)
        plate = self._current
        if plate is None or not plate.built or slot not in plate.wells:
            return None
        assert plate.truth is not None and plate.robot is not None and plate.now is not None
        well = plate.wells[slot].well
        od = (await self._read_plate(plate))[well]
        if od is None:
            return None  # an empty well: the reader has nothing to report
        ceiling = plate.robot.lab.reader.backend.model.max_absorbance
        return Reading(od750=od, saturated=od >= ceiling, at=plate.now, plate=plate.number,
                       well=well, elapsed_h=plate.truth.elapsed_h)

    async def telemetry(self, slot: str, now: datetime) -> Telemetry:
        if slot not in self.settings.slot_ids:
            raise ScreenError(f"no slot {slot!r}")
        await self.advance_to(now)
        plate = self._current
        if plate is None or slot not in plate.wells:
            return Telemetry(slot=slot, at=now, applied={}, dosed_ug={NITRATE: 0.0, PHOSPHATE: 0.0},
                             faults=(), command_id=None)
        well = plate.wells[slot]
        s = self.settings
        # 1 uL of a 1 mg/L stock carries 1 ng, so uL x mg/L / 1000 is micrograms.
        dosed = {name: (well.recipe.volumes_ul[name] * s.stock_mg_l(name) / 1000
                        if plate.built else 0.0)
                 for name in (NITRATE, PHOSPHATE)}
        return Telemetry(slot=slot, at=now, applied=dict(well.applied), dosed_ug=dosed,
                         faults=tuple(well.faults),
                         command_id=None if well.finished else well.command_id)
