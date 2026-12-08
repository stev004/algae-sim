"""A 96-well microplate as a simulated instrument. Standard library only.

Same rules as the reactor: the true contents of every well are hidden here, and
the outside world sees only what a plate reader measures and what a pipette was
*told* to deliver. The robot that does the pipetting (PyLabRobot) lives in the
optional ``algae_sim.lab`` package; this package is the plate, the incubator and
the reader it works on.

* ``layout``: well names, edge wells, and per-plate randomised layouts.
* ``plate``: the wells' true contents, growth in the incubator, evaporation,
  pipetting with error, and fault injection.
* ``reader``: an OD750 plate reader that reads vertically through each well.

Illustrative, not validated: see docs/model.md, "Microplate".
"""

from algae_sim.plate.layout import COLUMNS, ROWS, WELLS, is_edge, randomised_layout
from algae_sim.plate.plate import (
    Dispense,
    Incubator,
    Pipetting,
    Plate,
    PlateFaults,
    PlateSettings,
    Stock,
    WellState,
)
from algae_sim.plate.reader import PlateReader

__all__ = [
    "COLUMNS",
    "ROWS",
    "WELLS",
    "Dispense",
    "Incubator",
    "Pipetting",
    "Plate",
    "PlateFaults",
    "PlateReader",
    "PlateSettings",
    "Stock",
    "WellState",
    "is_edge",
    "randomised_layout",
]
