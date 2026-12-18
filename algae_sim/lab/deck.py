"""The deck layout of a Hamilton STARlet set up for the plate screen.

Left to right, by rail (a STARlet has 32 rails, 22.5 mm apart):

    rail 1   tip carrier       up to 5 racks of 96 x 300 uL tips
    rail 8   trough carrier    4 x 200 mL troughs: one per stock, in mixing order
    rail 11  plate carrier     the assay plate (Corning 96-well, 360 uL, flat bottom)
    rail 20  plate reader      algae-sim's OD750 model behind PyLabRobot's PlateReader

The labware are PyLabRobot's own definitions, so the dimensions and well
geometry are the real catalogue parts. The troughs are filled to what the setup
sheet declares; PyLabRobot's trackers then book every aspirate and dispense as
commanded. On this simulator they also stand in for the robot's run-time senses
(tip-presence and liquid-level detection): a rack that's emptier than the setup
sheet claims fails at pick-up with ``NoTipError``, a short trough at aspiration
with ``TooLittleLiquidError``.

PyLabRobot switches tip and volume tracking on and off with module-wide flags,
not per robot; ``build_deck`` turns both on, which affects any other PyLabRobot
deck in the same process.
"""

from __future__ import annotations

from dataclasses import dataclass

from pylabrobot.plate_reading import PlateReader as PlrPlateReader
from pylabrobot.plate_reading.backend import PlateReaderBackend
from pylabrobot.resources import (
    PLT_CAR_L5AC_A00,
    TIP_CAR_480_A00,
    Deck,
    Plate,
    TipRack,
    Trough,
    Trough_CAR_4R200_A00,
    cor_96_wellplate_360uL_Fb,
    hamilton_1_trough_200mL_Vb,
    hamilton_96_tiprack_300uL,
    set_tip_tracking,
    set_volume_tracking,
)
from pylabrobot.resources.hamilton import STARLetDeck

from algae_sim.lab.protocol import DeckSetup

TIP_CARRIER_RAILS = 1
TROUGH_CARRIER_RAILS = 8
PLATE_CARRIER_RAILS = 11
READER_RAILS = 20
ASSAY_PLATE = "assay_plate"


@dataclass(slots=True)
class LabDeck:
    """Handles on everything the robot uses, by role rather than by deck lookup."""

    deck: Deck
    tip_racks: list[TipRack]
    troughs: dict[str, Trough]
    plate: Plate
    reader: PlrPlateReader


def build_deck(setup: DeckSetup, reader_backend: PlateReaderBackend) -> LabDeck:
    """Lay out a STARlet deck as ``setup`` declares, and fill the troughs."""
    set_tip_tracking(True)
    set_volume_tracking(True)
    deck = STARLetDeck()

    tip_carrier = TIP_CAR_480_A00("tip_carrier")
    racks = [hamilton_96_tiprack_300uL(f"tips_{i + 1}") for i in range(setup.tip_racks)]
    for i, rack in enumerate(racks):
        tip_carrier[i] = rack
    deck.assign_child_resource(tip_carrier, rails=TIP_CARRIER_RAILS)

    trough_carrier = Trough_CAR_4R200_A00("trough_carrier")
    troughs: dict[str, Trough] = {}
    for i, source in enumerate(setup.sources):
        trough = hamilton_1_trough_200mL_Vb(f"trough_{source.name}")
        trough_carrier[i] = trough
        if source.volume_ul > trough.max_volume:
            raise ValueError(f"{source.name}: {source.volume_ul:g} uL won't fit a "
                             f"{trough.max_volume:g} uL trough")
        trough.tracker.set_volume(source.volume_ul)
        troughs[source.name] = trough
    deck.assign_child_resource(trough_carrier, rails=TROUGH_CARRIER_RAILS)

    plate_carrier = PLT_CAR_L5AC_A00("plate_carrier")
    plate = cor_96_wellplate_360uL_Fb(ASSAY_PLATE)
    plate_carrier[0] = plate
    deck.assign_child_resource(plate_carrier, rails=PLATE_CARRIER_RAILS)

    # Footprint of a typical SBS-format absorbance reader (illustrative).
    reader = PlrPlateReader("od_reader", size_x=135.0, size_y=100.0, size_z=60.0,
                            backend=reader_backend)
    deck.assign_child_resource(reader, location=deck.rails_to_location(READER_RAILS))
    return LabDeck(deck=deck, tip_racks=racks, troughs=troughs, plate=plate, reader=reader)
