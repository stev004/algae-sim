"""The liquid handler: runs a compiled protocol on PyLabRobot's simulator.

Two sets of books are kept, on purpose, as the reactor keeps command and applied
state apart:

* **PyLabRobot's trackers** hold what the robot *believes*: the commanded volume
  in every well and trough, and which tip spots are empty. That's all a real
  robot knows too.
* **``algae_sim.plate.Plate``** holds the truth: after each dispense the robot
  succeeds at, the same commanded volume goes through the plate's pipetting
  error model, and the *delivered* volume changes the well. ``Plate.log`` records
  both numbers for every well and stock, so the gap is auditable.

Nothing outside the simulator reads the truth directly. The plate reader sees it
only through ``AlgaeSimPlateReaderBackend``'s absorbance model.

Every run calls ``check`` first (the setup-sheet preflight, plus "is the plate
already used?"). If the deck turns out to differ from the setup sheet, a step
fails with PyLabRobot's own exception (``NoTipError``, ``TooLittleLiquidError``),
unwrapped, with a note naming the step it stopped at. Wells built before the
failure stay built, as on a real deck.

The pipetting error model is the project's own and illustrative (see
``algae_sim.plate.Pipetting``): PyLabRobot's simulator keeps books but has no
liquid classes and no error.
"""

from __future__ import annotations

from dataclasses import dataclass

from pylabrobot.liquid_handling import LiquidHandler
from pylabrobot.liquid_handling.backends.chatterbox import LiquidHandlerChatterboxBackend
from pylabrobot.liquid_handling.standard import Mix
from pylabrobot.resources import TipSpot
from pylabrobot.resources.errors import NoTipError

from algae_sim.lab.deck import LabDeck, build_deck
from algae_sim.lab.protocol import DeckSetup, PreflightError, Protocol, Step, preflight
from algae_sim.lab.reader import OD_WAVELENGTH_NM, AlgaeSimPlateReaderBackend
from algae_sim.plate import Plate, PlateReader

# Mixing the inoculum in: three cycles of 100 uL, about half a 200 uL well.
MIX_VOLUME_UL = 100.0
MIX_CYCLES = 3
MIX_FLOW_UL_S = 100.0


@dataclass(frozen=True, slots=True)
class StepRecord:
    """One step the robot finished, with the tip spots it used (if it took new ones)."""

    index: int
    step: Step
    tip_spots: tuple[str, ...]


class Robot:
    """A STARlet on PyLabRobot's simulator, pipetting into a hidden truth plate."""

    def __init__(self, setup: DeckSetup, truth: Plate, *,
                 reader_model: PlateReader | None = None) -> None:
        self.setup = setup
        self.truth = truth
        self.lab: LabDeck = build_deck(
            setup, AlgaeSimPlateReaderBackend(truth, reader_model))
        self.handler = LiquidHandler(backend=LiquidHandlerChatterboxBackend(num_channels=8),
                                     deck=self.lab.deck)
        # Tips are taken in a fixed order (rack 1 A1, B1, ... H12, then rack 2),
        # like a method's tip counter. It doesn't look before it picks: an empty
        # spot is discovered at pick-up, which is when a real robot finds out.
        self._tip_order: list[TipSpot] = [
            spot for rack in self.lab.tip_racks for spot in rack.get_all_items()
        ]
        self._next_tip = 0
        self.records: list[StepRecord] = []

    async def start(self) -> None:
        await self.handler.setup()
        await self.lab.reader.setup()

    async def stop(self) -> None:
        await self.handler.stop()
        await self.lab.reader.stop()

    # -- before anything moves -------------------------------------------------------

    def check(self, protocol: Protocol) -> None:
        """Setup-sheet preflight, then refuse a plate the robot's books say is used.

        Wells are single-use: dispensing into a well that already holds liquid
        would mix two experiments. The robot's own books (commanded volumes) are
        enough to catch that, so no truth is needed.
        """
        preflight(protocol, self.setup)
        used = sorted(
            {w for step in protocol.steps for w in step.wells
             if self.lab.plate.get_well(w).tracker.get_used_volume() > 0},
            key=lambda w: (int(w[1:]), w[0]),
        )
        if used:
            raise PreflightError([f"plate already used: {', '.join(used)} hold liquid"])

    # -- running -----------------------------------------------------------------------

    async def run(self, protocol: Protocol) -> list[StepRecord]:
        """Check, then perform every step. Returns this run's step records."""
        self.check(protocol)
        done: list[StepRecord] = []
        for index, step in enumerate(protocol.steps):
            try:
                record = await self._perform(index, step)
            except Exception as error:
                error.add_note(f"stopped at step {index + 1} of {len(protocol.steps)}: "
                               f"{step.stock} into column {step.column}; "
                               f"{len(done)} steps completed")
                raise
            done.append(record)
            self.records.append(record)
        return done

    async def _perform(self, index: int, step: Step) -> StepRecord:
        handler, plate = self.handler, self.lab.plate
        channels = list(step.channels)
        spots: list[TipSpot] = []
        if step.pick_up:
            spots = self._take_tips(len(step.pick_up))
            await handler.pick_up_tips(spots, use_channels=list(step.pick_up))

        trough = self.lab.troughs[step.stock]
        volumes = list(step.volumes_ul)
        await handler.aspirate([trough] * len(channels), vols=volumes, use_channels=channels)
        mix = ([Mix(volume=MIX_VOLUME_UL, repetitions=MIX_CYCLES, flow_rate=MIX_FLOW_UL_S)]
               * len(channels) if step.mix else None)
        await handler.dispense([plate.get_well(w) for w in step.wells], vols=volumes,
                               use_channels=channels, mix=mix)

        # The robot's books now say the commanded volume arrived. The truth plate
        # decides what really did. Capacity was already checked on the commanded
        # books (preflight and PyLabRobot), which is all a real robot can see; hidden
        # over-delivery must not abort the step halfway, so the truth spills instead.
        stock = self.setup.source(step.stock).stock
        for well, volume in zip(step.wells, step.volumes_ul, strict=True):
            self.truth.dispense(well, stock, volume, refuse_overfill=False)

        if step.discard_after:
            await handler.discard_tips()
        return StepRecord(index=index, step=step, tip_spots=tuple(s.name for s in spots))

    def _take_tips(self, n: int) -> list[TipSpot]:
        spots = self._tip_order[self._next_tip:self._next_tip + n]
        if len(spots) < n:
            # Only reachable if the deck has fewer racks than preflight was told.
            raise NoTipError(f"tip counter is past the last rack: wanted {n} more tips")
        self._next_tip += n
        return spots

    # -- the plate reader --------------------------------------------------------------

    async def move_plate_to_reader(self) -> None:
        """The gripper carries the assay plate to the reader (and leaves it there)."""
        await self.handler.move_plate(self.lab.plate, self.lab.reader)

    async def read_od(self) -> dict[str, float | None]:
        """Read OD750 through PyLabRobot's ``PlateReader``; returns well -> absorbance."""
        results = await self.lab.reader.read_absorbance(
            wavelength=OD_WAVELENGTH_NM, use_new_return_type=True)
        data = results[0]["data"]
        plate = self.lab.plate
        return {
            well.get_identifier(): data[well.get_row()][well.get_column()]
            for well in plate.get_all_items()
        }

    # -- the two sets of books ---------------------------------------------------------

    def commanded_ul(self, well: str) -> float:
        """What the robot believes is in ``well`` (PyLabRobot's volume tracker)."""
        return self.lab.plate.get_well(well).tracker.get_used_volume()

    def trough_ul(self, stock: str) -> float:
        """What the robot believes is left in a stock's trough."""
        return self.lab.troughs[stock].tracker.get_used_volume()

    @property
    def tips_used(self) -> int:
        return self._next_tip
