"""Nitrogen and phosphorus limitation (Droop cell-quota model). NOT validated.

Off unless a culture is given ``NutrientParams``: with it off, the reactor behaves
exactly as before (a test pins this), because every published number in the
project sits on the growth model.

Why a cell-quota (Droop) model rather than growth on the external concentration
(Monod): algae take nutrients up faster than they use them and store the surplus.
A culture keeps growing for days after the medium is empty, living off its
stores, which is what batch data show. So:

* **Uptake** is Michaelis-Menten on the external concentration, and slows as the
  cell fills up: ``v = v_max · S/(K + S) · (Q_max - Q)/(Q_max - Q_min)``.
* **Growth** depends on the internal quota ``Q``, not on ``S``:
  ``f(Q) = (1 - Q_min/Q) / (1 - Q_min/Q_max)``. That is Droop's curve, scaled so a
  full cell grows at the model's normal top speed: ``f = 1`` at ``Q_max``, 0 at
  ``Q_min``. The growth model's μ_max keeps its meaning.
* **The scarcer nutrient limits** (Liebig's law of the minimum): growth uses the
  smaller of the nitrogen and phosphorus factors.
* **Growth dilutes the quota.** New biomass is made from what the cells hold, so
  quota falls as cells divide unless uptake keeps up.

When nutrients are on, the growth model's logistic cap (``carrying_capacity``) is
switched off. It was a crude stand-in for nutrient limits; keeping both would
count them twice. Self-shading and the nutrients set the ceiling instead.

Units: biomass g dry weight/L; quotas g of the element per g dry weight; external
concentrations mg of the element per L (mg N/L, mg P/L); uptake g element per g
dry weight per hour.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class NutrientKinetics:
    """Droop parameters for one element."""

    quota_min: float  # g element / g dw: growth stops here
    quota_max: float  # g element / g dw: a full cell
    uptake_max_per_h: float  # g element / g dw / h at saturating concentration
    half_saturation_mg_l: float  # mg element / L at which uptake runs at half speed

    def __post_init__(self) -> None:
        if not 0 < self.quota_min < self.quota_max:
            raise ValueError("require 0 < quota_min < quota_max")
        if self.uptake_max_per_h <= 0 or self.half_saturation_mg_l <= 0:
            raise ValueError("uptake_max and half_saturation must be positive")

    def growth_factor(self, quota: float) -> float:
        """Droop growth response, 0 at quota_min and 1 at quota_max."""
        if quota <= self.quota_min:
            return 0.0
        return min(1.0, (1 - self.quota_min / quota) / (1 - self.quota_min / self.quota_max))

    def uptake_per_h(self, concentration_mg_l: float, quota: float) -> float:
        """Specific uptake rate (g element / g dw / h); slows as the cell fills."""
        if concentration_mg_l <= 0 or quota >= self.quota_max:
            return 0.0
        room = (self.quota_max - quota) / (self.quota_max - self.quota_min)
        saturation = concentration_mg_l / (self.half_saturation_mg_l + concentration_mg_l)
        return self.uptake_max_per_h * saturation * min(1.0, room)


# Literature values, chosen 2026-12-08 before any check against data. Sources,
# conversions and confidence: docs/model.md, "Nutrients". No complete Droop set
# for nitrate-grown C. vulgaris could be read, so most values come from a
# Chlorella-dominated culture (Wagner et al. 2016) and are low-to-medium
# confidence. Illustrative, not validated.
@dataclass(frozen=True, slots=True)
class NutrientParams:
    nitrogen: NutrientKinetics = NutrientKinetics(
        quota_min=0.03,  # C. vulgaris CCAP 211/11B (Adesanya 2014, via Bekirogullari 2020)
        quota_max=0.125,  # Wagner 2016, 1 L batches: 0.09 gN/gCOD / 0.72
        uptake_max_per_h=0.125,  # Wagner 2016 k_NO 2.13 /d per gCOD / 0.72 = 3.0 /d
        half_saturation_mg_l=6.9,  # Wagner 2016, nitrate uptake
    )
    phosphorus: NutrientKinetics = NutrientKinetics(
        quota_min=0.0029,  # Wagner 2016, 1 L: 0.0021 gP/gCOD / 0.72
        quota_max=0.026,  # Wagner 2016, 1 L: 0.019 gP/gCOD / 0.72
        uptake_max_per_h=0.28,  # Wagner 2016 k_PO4 4.84 /d per gCOD / 0.72 = 6.7 /d
        half_saturation_mg_l=4.7,  # Wagner 2016
    )


@dataclass(slots=True)
class NutrientState:
    """True nutrient state of one culture: external concentrations and cell quotas."""

    nitrogen_mg_l: float
    phosphorus_mg_l: float
    nitrogen_quota: float
    phosphorus_quota: float

    @classmethod
    def inoculated(
        cls,
        params: NutrientParams,
        *,
        nitrogen_mg_l: float,
        phosphorus_mg_l: float,
        nitrogen_quota: float | None = None,
        phosphorus_quota: float | None = None,
    ) -> NutrientState:
        """Medium plus inoculum. Quotas default to full: cells grown nutrient-replete.

        Pass lower quotas for a starved or washed inoculum. Medium carried over
        with the inoculum belongs in the concentrations.
        """
        if nitrogen_mg_l < 0 or phosphorus_mg_l < 0:
            raise ValueError("concentrations must be non-negative")
        return cls(
            nitrogen_mg_l=nitrogen_mg_l,
            phosphorus_mg_l=phosphorus_mg_l,
            nitrogen_quota=params.nitrogen.quota_max if nitrogen_quota is None else nitrogen_quota,
            phosphorus_quota=(
                params.phosphorus.quota_max if phosphorus_quota is None else phosphorus_quota
            ),
        )

    def growth_factor(self, params: NutrientParams) -> float:
        """Liebig: the scarcer nutrient sets the pace."""
        return min(
            params.nitrogen.growth_factor(self.nitrogen_quota),
            params.phosphorus.growth_factor(self.phosphorus_quota),
        )


def step_nutrients(
    state: NutrientState,
    params: NutrientParams,
    *,
    biomass_before_g_l: float,
    biomass_after_g_l: float,
    dt_s: float,
    died_g_l: float = 0.0,
) -> None:
    """Advance uptake and quota dilution over one step, in place.

    ``died_g_l`` is the biomass lost to *death* in the step (heat stress, a crash,
    grazers), passed separately because growth and death happen in the same step
    and the net change can't say how much of each: dead cells take their quota
    with them, new cells share what the survivors hold. Maintenance respiration
    is not death: it lowers dry weight while the cells keep their nutrients, so
    it is left in the net change, where it raises the quota.

    Uptake is limited both by what's in the medium and by the room left in the
    cells, so concentrations never go negative and no quota passes ``quota_max``,
    whatever the step length.
    """
    hours = dt_s / 3600
    x0 = biomass_before_g_l
    x1 = biomass_after_g_l
    if x0 <= 0:
        return
    died = min(max(died_g_l, 0.0), x0)
    for element in ("nitrogen", "phosphorus"):
        kinetics: NutrientKinetics = getattr(params, element)
        conc = getattr(state, f"{element}_mg_l")
        quota = getattr(state, f"{element}_quota")
        room_g_l = max(0.0, (kinetics.quota_max - quota) * (x0 - died))
        taken_g_l = min(kinetics.uptake_per_h(conc, quota) * x0 * hours, conc / 1000, room_g_l)
        held_g_l = quota * (x0 - died) + taken_g_l  # the dead took their share away
        new_quota = quota if x1 <= 0 else min(kinetics.quota_max, held_g_l / x1)
        setattr(state, f"{element}_mg_l", max(0.0, conc - taken_g_l * 1000))
        setattr(state, f"{element}_quota", new_quota)
