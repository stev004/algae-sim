"""The true state of a 96-well plate: what's really in each well, and how it grows.

Three things make a plate different from the reactor, and each is modelled:

* **A short light path.** Light enters through the bottom (or top) and crosses
  only the liquid column: about 6 mm for 200 uL in a standard well, against the
  reactor's 5 cm. Self-shading uses that height, which changes as water
  evaporates.
* **Evaporation, worst at the edge.** Wells lose water over days, and the outer
  ring loses it fastest. Cells and nutrients stay behind, so concentrations rise
  and the column gets shorter. That is the edge effect, and it comes through the
  biology here, not as a fudge on the reader.
* **No CO2 dosing and no pH control.** The medium is declared buffered at a
  fixed pH and carbon is declared not limiting. Both are assumptions, stated in
  docs/model.md, and the carbon one is exactly what the Pinto check questioned.

Pipetting goes through ``dispense``: it takes the *commanded* volume (what the
robot believes) and delivers a different *true* volume (the pipette's error),
the plate's version of command vs applied. Only the true volumes change the
well; the robot's own bookkeeping (PyLabRobot) only ever knows the commanded
ones. Every dispense is logged with both, so the gap is auditable.

Illustrative values throughout; see docs/model.md, "Microplate".
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field, replace

from algae_sim.carbon import PhGrowthParams, ph_factor
from algae_sim.growth import GrowthParams, death_rate_per_h, step_biomass
from algae_sim.nutrients import NutrientParams, NutrientState, step_nutrients
from algae_sim.plate.layout import WELLS, is_edge


@dataclass(frozen=True, slots=True)
class Stock:
    """A source liquid: medium, a nutrient stock or the inoculum."""

    name: str
    nitrogen_mg_l: float = 0.0
    phosphorus_mg_l: float = 0.0
    biomass_g_l: float = 0.0  # cells, for the inoculum


@dataclass(frozen=True, slots=True)
class Incubator:
    """One temperature and one light level for the whole plate."""

    temperature_c: float = 28.0
    light_umol_m2_s: float = 150.0


@dataclass(frozen=True, slots=True)
class Pipetting:
    """Pipette error model (illustrative; PyLabRobot's simulator has no liquid classes).

    Random error (CV) grows at small volumes, as it does for air-displacement
    pipettes: ``cv = cv_floor + cv_small_ul / volume``. ``bias`` is a systematic
    fraction (a mis-calibrated channel). Values are typical of manufacturer specs,
    not measured on any instrument.
    """

    cv_floor: float = 0.01  # 1 % at large volumes
    cv_small_ul: float = 0.1  # adds 5 % at 2 uL, 1 % at 10 uL
    bias: float = 0.0

    def delivered(self, commanded_ul: float, rng: random.Random) -> float:
        cv = self.cv_floor + self.cv_small_ul / max(commanded_ul, 1e-9)
        return max(0.0, commanded_ul * (1 + self.bias) * (1 + cv * rng.gauss(0.0, 1.0)))


@dataclass(frozen=True, slots=True)
class PlateFaults:
    """Fault injection, per plate. Physical well names."""

    missed_aspiration: frozenset[str] = frozenset()  # the tip drew air: nothing delivered
    contaminated: frozenset[str] = frozenset()  # grazers eat the culture from day 1
    contamination_after_h: float = 24.0
    contamination_loss_per_h: float = 0.15


@dataclass(frozen=True, slots=True)
class PlateSettings:
    well_area_mm2: float = 32.2  # flat-bottom 96-well, ~6.4 mm diameter (typical)
    max_volume_ul: float = 360.0
    # Evaporation in a humidified incubator with a lid (illustrative): interior
    # wells lose little; the outer ring several times more.
    evaporation_ul_per_day: float = 1.0
    edge_evaporation_ul_per_day: float = 5.0
    buffered_ph: float = 7.5  # declared: buffered medium, no pH drift
    dt_s: float = 300.0  # 5 minutes: fine for growth and uptake rates of order 0.1 /h
    seed: int = 0
    pipetting: Pipetting = field(default_factory=Pipetting)
    faults: PlateFaults = field(default_factory=PlateFaults)
    growth: GrowthParams = field(default_factory=GrowthParams)
    nutrients: NutrientParams = field(default_factory=NutrientParams)
    ph_growth: PhGrowthParams = field(default_factory=PhGrowthParams)

    def __post_init__(self) -> None:
        if self.well_area_mm2 <= 0 or self.max_volume_ul <= 0 or self.dt_s <= 0:
            raise ValueError("well area, max volume and dt must be positive")


@dataclass(slots=True)
class WellState:
    """The hidden truth of one well. Masses, so evaporation can't change them."""

    volume_ul: float = 0.0
    biomass_mg: float = 0.0
    nitrogen_mg: float = 0.0  # dissolved, in the medium
    phosphorus_mg: float = 0.0
    nitrogen_quota: float = 0.0  # in the cells, g N / g dw
    phosphorus_quota: float = 0.0
    inoculated_h: float | None = None

    def mg_per_l(self, mass_mg: float) -> float:
        """A mass in this well as a concentration, mg/L (0 for an empty well)."""
        return 0.0 if self.volume_ul <= 0 else mass_mg / (self.volume_ul * 1e-6)

    @property
    def biomass_g_l(self) -> float:
        return self.mg_per_l(self.biomass_mg) / 1000


@dataclass(frozen=True, slots=True)
class Dispense:
    """One pipetting step, as the plate experienced it."""

    well: str
    stock: str
    commanded_ul: float
    delivered_ul: float
    at_h: float
    spilled_ul: float = 0.0  # a pipetting error took the well past its capacity


class Plate:
    """A plate in an incubator. Time only moves through ``advance``."""

    def __init__(self, settings: PlateSettings | None = None,
                 incubator: Incubator | None = None) -> None:
        self.settings = settings or PlateSettings()
        self.incubator = incubator or Incubator()
        self.wells: dict[str, WellState] = {w: WellState() for w in WELLS}
        self.elapsed_h = 0.0
        self.log: list[Dispense] = []
        self._rng = random.Random(self.settings.seed)
        self._carry_s = 0.0  # time asked for but not yet a whole step

    # -- pipetting ------------------------------------------------------------------

    def dispense(self, well: str, stock: Stock, commanded_ul: float, *,
                 refuse_overfill: bool = True) -> float:
        """Add ``commanded_ul`` of ``stock`` as a real pipette would. Returns true uL.

        By default this raises if the well would overflow, standing in for a liquid
        handler's volume check. That check uses this plate's *true* volume, which a
        real robot can't see. A caller that keeps its own commanded books and has
        already checked capacity against them (``algae_sim.lab.Robot``) passes
        ``refuse_overfill=False``: then hidden over-delivery can't abort a run that
        is safe on paper, and any excess simply spills, as it would on the bench.
        """
        if well not in self.wells:
            raise KeyError(f"no well {well!r}")
        if commanded_ul <= 0:
            raise ValueError("commanded volume must be positive")
        state = self.wells[well]
        if refuse_overfill and state.volume_ul + commanded_ul > self.settings.max_volume_ul:
            raise ValueError(f"{well} would hold {state.volume_ul + commanded_ul:g} uL, "
                             f"more than {self.settings.max_volume_ul:g}")
        if well in self.settings.faults.missed_aspiration:
            delivered = 0.0
        else:
            delivered = self.settings.pipetting.delivered(commanded_ul, self._rng)
        if delivered == 0:
            self.log.append(Dispense(well, stock.name, commanded_ul, 0.0, self.elapsed_h))
            return 0.0
        litres = delivered * 1e-6
        cells_mg = stock.biomass_g_l * 1000 * litres
        if cells_mg > 0:
            self._add_cells(state, cells_mg)
        state.volume_ul += delivered
        state.nitrogen_mg += stock.nitrogen_mg_l * litres
        state.phosphorus_mg += stock.phosphorus_mg_l * litres
        # The check above used the commanded volume, as a robot's would; a pipetting
        # error can still overfill. The excess spills, carrying its share of the mix.
        spilled = max(0.0, state.volume_ul - self.settings.max_volume_ul)
        if spilled:
            keep = self.settings.max_volume_ul / state.volume_ul
            state.volume_ul = self.settings.max_volume_ul
            state.biomass_mg *= keep
            state.nitrogen_mg *= keep
            state.phosphorus_mg *= keep
        self.log.append(Dispense(well, stock.name, commanded_ul, delivered, self.elapsed_h,
                                 spilled_ul=spilled))
        return delivered

    def _add_cells(self, state: WellState, cells_mg: float) -> None:
        """Inoculum arrives with full quotas (grown nutrient-replete); mix them in."""
        full_n = self.settings.nutrients.nitrogen.quota_max
        full_p = self.settings.nutrients.phosphorus.quota_max
        total = state.biomass_mg + cells_mg
        state.nitrogen_quota = (state.nitrogen_quota * state.biomass_mg + full_n * cells_mg) / total
        state.phosphorus_quota = (
            state.phosphorus_quota * state.biomass_mg + full_p * cells_mg
        ) / total
        state.biomass_mg = total
        if state.inoculated_h is None:
            state.inoculated_h = self.elapsed_h

    # -- time -------------------------------------------------------------------------

    def path_length_m(self, well: str) -> float:
        """Liquid height: the light path through the culture, and the reader's path."""
        return self.wells[well].volume_ul / self.settings.well_area_mm2 / 1000

    def advance(self, hours: float) -> None:
        if hours < 0:
            raise ValueError("time doesn't run backwards")
        s = self.settings
        # Carry any part-step over to the next call, so many short advances add up
        # to the same plate as one long one (rounding each would drop them).
        total_s = self._carry_s + hours * 3600
        steps = int(total_s // s.dt_s + 1e-9)
        self._carry_s = max(0.0, total_s - steps * s.dt_s)
        for _ in range(steps):
            for name, state in self.wells.items():
                self._step(name, state)
            self.elapsed_h += s.dt_s / 3600

    def _step(self, name: str, state: WellState) -> None:
        s = self.settings
        hours = s.dt_s / 3600
        loss_ul = (s.edge_evaporation_ul_per_day if is_edge(name)
                   else s.evaporation_ul_per_day) * hours / 24
        if state.volume_ul <= 0:
            return
        if state.biomass_mg > 0:
            self._grow(name, state)
        state.volume_ul = max(0.0, state.volume_ul - loss_ul)  # water leaves; masses stay

    def _grow(self, name: str, state: WellState) -> None:
        s = self.settings
        params = replace(s.growth, light_path_m=max(self.path_length_m(name), 1e-6))
        litres = state.volume_ul * 1e-6
        nutrients = NutrientState(
            nitrogen_mg_l=state.nitrogen_mg / litres,
            phosphorus_mg_l=state.phosphorus_mg / litres,
            nitrogen_quota=state.nitrogen_quota,
            phosphorus_quota=state.phosphorus_quota,
        )
        before = state.biomass_g_l
        after = step_biomass(
            before, self.incubator.temperature_c, self.incubator.light_umol_m2_s, params,
            s.dt_s, ph_factor(s.buffered_ph, s.ph_growth), nutrients.growth_factor(s.nutrients),
        )
        contaminated = (name in s.faults.contaminated and state.inoculated_h is not None
                        and self.elapsed_h - state.inoculated_h >= s.faults.contamination_after_h)
        # Death takes nutrients away with the cells (grazers eat them); maintenance
        # respiration, inside step_biomass, doesn't.
        died = before * death_rate_per_h(self.incubator.temperature_c, params) * s.dt_s / 3600
        if contaminated:
            grazed = after * (1 - math.exp(-s.faults.contamination_loss_per_h * s.dt_s / 3600))
            after -= grazed
            died += grazed
        step_nutrients(nutrients, s.nutrients, biomass_before_g_l=before,
                       biomass_after_g_l=after, dt_s=s.dt_s, died_g_l=died)
        state.biomass_mg = after * 1000 * litres
        state.nitrogen_mg = nutrients.nitrogen_mg_l * litres
        state.phosphorus_mg = nutrients.phosphorus_mg_l * litres
        state.nitrogen_quota = nutrients.nitrogen_quota
        state.phosphorus_quota = nutrients.phosphorus_quota
