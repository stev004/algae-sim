"""An OD750 plate reader that reads vertically through each well.

What it reports is absorbance through the liquid column, not OD per centimetre:

    A = blank + OD750_per_g_per_l x biomass (g/L) x path (cm) + noise

The project's 3.2 OD per g/L is for a 1 cm cuvette; a 200 uL well is about
0.6 cm deep, so the same culture reads about 40 % lower here. The path also
shrinks as water evaporates while the cells stay, so the two effects roughly
cancel in a vertical read: concentration up, column down. Real readers offer a
"pathlength correction" for this; the raw value is reported here, with the
path, so analysis can do its own.

The reader only sees each well's true contents through this formula. It never
reports biomass, nitrogen or anything else the simulator knows.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from algae_sim.instruments import OD750_PER_G_PER_L
from algae_sim.plate.plate import Plate


@dataclass(slots=True)
class PlateReader:
    blank: float = 0.04  # plastic plus clear medium (illustrative)
    noise_sd: float = 0.003
    max_absorbance: float = 3.5  # detector saturates here
    od_per_g_per_l_cm: float = OD750_PER_G_PER_L
    rng: random.Random = field(default_factory=lambda: random.Random(7))

    def read(self, plate: Plate, wells: list[str] | None = None) -> dict[str, float | None]:
        """Absorbance at 750 nm per well; None for an empty well (nothing to read)."""
        out: dict[str, float | None] = {}
        for name in wells or list(plate.wells):
            state = plate.wells[name]
            if state.volume_ul <= 0:
                out[name] = None
                continue
            path_cm = plate.path_length_m(name) * 100
            raw = (self.blank + self.od_per_g_per_l_cm * state.biomass_g_l * path_cm
                   + self.rng.gauss(0.0, self.noise_sd))
            out[name] = round(min(max(raw, 0.0), self.max_absorbance), 4)
        return out

    def path_length_cm(self, plate: Plate, well: str) -> float:
        """The path a reader with pathlength correction would estimate (water peak)."""
        return plate.path_length_m(well) * 100
