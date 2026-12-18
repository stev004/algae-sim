"""The plate screen's liquid-handling robot, on PyLabRobot's simulator (optional ``lab`` extra).

PyLabRobot lives only in this package; the core ``algae_sim`` stays standard-library.
Install with ``uv sync --extra lab``.

* ``protocol``: recipes compiled into 8-channel steps, and the preflight checks
  (tips, trough volumes with dead volume, tip range, well capacity).
* ``deck``: a Hamilton STARlet deck with tips, four stock troughs, the assay
  plate and a plate reader, from PyLabRobot's labware library.
* ``robot``: runs a protocol; PyLabRobot books the commanded volumes, the hidden
  ``algae_sim.plate.Plate`` receives the delivered ones (with pipetting error).
* ``reader``: a PyLabRobot ``PlateReaderBackend`` reading OD750 from that plate.
* ``screen``: robot, incubator and reader as one device that takes a nitrate and
  phosphate level per well slot, builds each plate in one pass and reads it.

Simulated and illustrative throughout: the pipetting error, dead volumes and
plate effects are teaching models, not measurements of any instrument.
"""

from algae_sim.lab.deck import LabDeck, build_deck
from algae_sim.lab.protocol import (
    DeckSetup,
    PreflightError,
    Protocol,
    Recipe,
    Source,
    Step,
    compile_protocol,
    preflight,
)
from algae_sim.lab.reader import AlgaeSimPlateReaderBackend
from algae_sim.lab.robot import Robot, StepRecord
from algae_sim.lab.screen import PlateScreen, ScreenError, ScreenSettings

__all__ = [
    "AlgaeSimPlateReaderBackend",
    "DeckSetup",
    "LabDeck",
    "PlateScreen",
    "PreflightError",
    "Protocol",
    "Recipe",
    "Robot",
    "ScreenError",
    "ScreenSettings",
    "Source",
    "Step",
    "StepRecord",
    "build_deck",
    "compile_protocol",
    "preflight",
]
