"""A PyLabRobot plate-reader backend whose numbers come from the simulated wells.

PyLabRobot splits an instrument into a front end (``PlateReader``: the same calls
for every make of reader) and a backend (the driver for one make). Its own
simulator backend, the "chatterbox", returns fixed zeros. This backend instead
asks ``algae_sim.plate.PlateReader`` to read the hidden truth plate, so code
written against PyLabRobot's ``PlateReader`` gets OD750 values that respond to
what was pipetted and how the wells grew.

The truth/measurement boundary holds: this backend returns absorbance only,
through the reader model's noise, blank and saturation. It never hands back
biomass or nutrient levels. Only absorbance at 750 nm exists in the model, so
other wavelengths, luminescence and fluorescence are refused rather than faked.
"""

from __future__ import annotations

import math

from pylabrobot.plate_reading.backend import PlateReaderBackend
from pylabrobot.resources import Plate as PlrPlate
from pylabrobot.resources import Well

from algae_sim.plate import Plate, PlateReader

OD_WAVELENGTH_NM = 750


class AlgaeSimPlateReaderBackend(PlateReaderBackend):
    """Reads OD750 from ``truth`` through ``model`` (algae-sim's vertical-read reader)."""

    def __init__(self, truth: Plate, model: PlateReader | None = None) -> None:
        super().__init__()
        self.truth = truth
        self.model = model or PlateReader()

    async def setup(self) -> None:
        """Nothing to connect to: the instrument is a model in this process."""

    async def stop(self) -> None:
        """Nothing to disconnect."""

    async def open(self) -> None:
        """Plate out. The drawer isn't modelled."""

    async def close(self, plate: PlrPlate | None) -> None:
        """Plate in. The drawer isn't modelled."""

    async def read_absorbance(self, plate: PlrPlate, wells: list[Well],
                              wavelength: int) -> list[dict]:
        """One absorbance read of ``wells``, in PyLabRobot's result format.

        ``data`` is rows x columns, ``None`` where a well wasn't asked for or is
        empty. ``time`` is simulated seconds since the plate was started (not the
        wall clock, so runs are reproducible). ``temperature`` is unknown: the
        model has no reader chamber, so it reports NaN as PyLabRobot's own
        simulator does, rather than inventing one.
        """
        if wavelength != OD_WAVELENGTH_NM:
            raise ValueError(f"the simulated reader models OD{OD_WAVELENGTH_NM} only, "
                             f"not {wavelength} nm")
        names = [well.get_identifier() for well in wells]
        reads = self.model.read(self.truth, names)
        data: list[list[float | None]] = [
            [None] * plate.num_items_x for _ in range(plate.num_items_y)
        ]
        for well, name in zip(wells, names, strict=True):
            data[well.get_row()][well.get_column()] = reads[name]
        return [{
            "wavelength": wavelength,
            "time": self.truth.elapsed_h * 3600,
            "temperature": math.nan,
            "data": data,
        }]

    async def read_luminescence(self, plate: PlrPlate, wells: list[Well],
                                focal_height: float) -> list[dict]:
        raise NotImplementedError("the simulated reader models absorbance only")

    async def read_fluorescence(self, plate: PlrPlate, wells: list[Well],
                                excitation_wavelength: int, emission_wavelength: int,
                                focal_height: float) -> list[dict]:
        raise NotImplementedError("the simulated reader models absorbance only")
