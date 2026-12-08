"""Inorganic-carbon supply limitation. NOT validated; off unless a culture asks for it.

Why this exists: ``algae_sim.carbon`` assumes the reactor doses CO2 to hold pH, so
carbon is never short. A culture sparged with plain air (or a microplate well
with only surface gas exchange) gets its carbon through the gas-liquid
interface, and that transfer caps how fast it can fix carbon however much light
it has. See docs/validation-carbon.md for the check this was built for.

The model, all in mol per litre of culture:

* **One dissolved inorganic carbon (DIC) pool,** split into CO2(aq), HCO3- and
  CO3-- by the carbonate equilibria at the culture's pH and temperature
  (constants from Plummer & Busenberg 1982, zero ionic strength). Speciation is
  taken as instantaneous; uncatalysed CO2 hydration takes tens of seconds, which
  is short next to the hour-scale transfer here.
* **Gas-liquid transfer** feeds only CO2(aq): ``kLa · (C* - CO2(aq))``, where C*
  comes from Henry's law at the gas's CO2 partial pressure. kLa and the gas are
  properties of the vessel, not the alga (``GasExchange``), so a sparged reactor
  and an unsparged plate well differ only in those numbers.
* **Growth responds to CO2(aq), Monod-style,** ``f_C = CO2 / (K + CO2)``.
  Monod on CO2 rather than DIC because Chlorella takes up mainly CO2 at neutral
  pH (Shelp & Canvin, as used by Yoshida et al. 2023, whose K is used here).
* **Carbon and light co-limit one process,** photosynthesis, so they combine as
  a minimum, layer by layer through the culture (as in the Farquhar-von
  Caemmerer-Berry leaf model; Yoshida 2023 saw the same switch from
  carbon-limited to light-limited Chlorella photosynthesis). Multiplying them
  would slow a light-limited culture for lack of carbon it couldn't use.
  Nitrogen still multiplies (Droop's quota scales the cell's whole capacity).
* **Every gram of gross production takes 1.83 g CO2 out of the pool, and losses
  (maintenance respiration) put it back.** So carbon in the pool plus carbon in
  biomass changes only by gas transfer and dosing (tested).

Simplifications to keep in mind: no activity corrections, kLa doesn't change with
temperature or biomass, gas composition is fixed (no depletion along a bubble),
and pH is set elsewhere (by ``algae_sim.carbon`` or a titrant), not computed from
the carbonate system and alkalinity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

CO2_G_PER_MOL = 44.01


def carbonate_constants(temperature_c: float) -> tuple[float, float, float]:
    """(K_H mol/L/atm, K1 mol/L, K2 mol/L) for fresh water at zero ionic strength.

    Plummer & Busenberg 1982, Geochim. Cosmochim. Acta 46:1011,
    doi:10.1016/0016-7037(82)90056-4, valid 0-90 degC. At 25 degC: K_H 0.0340,
    pK1 6.352, pK2 10.329 (a test checks these).
    """
    t = temperature_c + 273.15
    log_t = math.log10(t)
    log_kh = 108.3865 + 0.01985076 * t - 6919.53 / t - 40.45154 * log_t + 669365.0 / t**2
    log_k1 = (-356.3094 - 0.06091964 * t + 21834.37 / t + 126.8339 * log_t
              - 1684915.0 / t**2)
    log_k2 = -107.8871 - 0.03252849 * t + 5151.79 / t + 38.92561 * log_t - 563713.9 / t**2
    return 10**log_kh, 10**log_k1, 10**log_k2


def co2_fraction(ph: float, temperature_c: float) -> float:
    """Fraction of DIC present as CO2(aq) at this pH: about 0.11 at pH 7.25, 25 degC."""
    _, k1, k2 = carbonate_constants(temperature_c)
    h = 10**-ph
    return 1.0 / (1.0 + k1 / h + k1 * k2 / h**2)


@dataclass(frozen=True, slots=True)
class GasExchange:
    """How a vessel exchanges CO2 with its gas: a property of the vessel, not the alga.

    The default is the check's central estimate for Pinto 2026's 3 L stirred,
    air-sparged vessel (1 vvm, 150 rpm). It is uncertain by about a factor of
    two either way; sources and the arithmetic are in docs/model.md, "Carbon
    supply". A microplate well would have a far lower kLa and no sparging.
    """

    kla_co2_per_h: float = 9.0
    gas_co2_ppm: float = 420.0  # air
    pressure_atm: float = 1.0

    def __post_init__(self) -> None:
        if self.kla_co2_per_h < 0 or self.gas_co2_ppm < 0 or self.pressure_atm <= 0:
            raise ValueError("kLa and gas CO2 must be >= 0 and pressure positive")

    def saturation_co2_mol_l(self, temperature_c: float) -> float:
        """C*: CO2(aq) in equilibrium with the gas, Henry's law. About 14 uM for air at 25 degC."""
        k_h, _, _ = carbonate_constants(temperature_c)
        return k_h * self.pressure_atm * self.gas_co2_ppm * 1e-6


@dataclass(frozen=True, slots=True)
class CarbonSupplyParams:
    gas: GasExchange = field(default_factory=GasExchange)
    # Monod half-saturation on CO2(aq): Yoshida et al. 2023, Algal Res. 69:102934,
    # doi:10.1016/j.algal.2022.102934, C. sorokiniana, 37 degC, high light. Low-medium
    # confidence for C. vulgaris; the authors note a Monod fit is a simplification.
    half_saturation_co2_mol_l: float = 6.4e-6
    # 1.83 g CO2 per g biomass, the same value as algae_sim.carbon (Chisti 2007).
    co2_per_g_biomass: float = 1.83

    def __post_init__(self) -> None:
        if self.half_saturation_co2_mol_l <= 0 or self.co2_per_g_biomass <= 0:
            raise ValueError("half saturation and CO2 per biomass must be positive")

    def mol_co2_per_g_biomass(self) -> float:
        return self.co2_per_g_biomass / CO2_G_PER_MOL


@dataclass(slots=True)
class CarbonPool:
    """True dissolved inorganic carbon of one culture, mol/L."""

    dic_mol_l: float

    @classmethod
    def at_start(
        cls,
        params: CarbonSupplyParams,
        *,
        ph: float,
        temperature_c: float,
        medium_dic_mol_l: float | None = None,
    ) -> CarbonPool:
        """The medium's DIC if given (from its bicarbonate), else at equilibrium with the gas."""
        if medium_dic_mol_l is not None:
            if medium_dic_mol_l < 0:
                raise ValueError("medium DIC must be non-negative")
            return cls(medium_dic_mol_l)
        c_star = params.gas.saturation_co2_mol_l(temperature_c)
        return cls(c_star / co2_fraction(ph, temperature_c))

    def co2_mol_l(self, ph: float, temperature_c: float) -> float:
        return self.dic_mol_l * co2_fraction(ph, temperature_c)

    def growth_factor(self, params: CarbonSupplyParams, ph: float, temperature_c: float) -> float:
        """Monod on CO2(aq), 0..1. Caps the light response layer by layer (see module doc)."""
        co2 = self.co2_mol_l(ph, temperature_c)
        return co2 / (params.half_saturation_co2_mol_l + co2)


def transfer_mol_l(
    pool: CarbonPool, params: CarbonSupplyParams, *, ph: float, temperature_c: float, dt_s: float
) -> float:
    """DIC gained from the gas over one step (negative when CO2 escapes); doesn't apply it.

    At fixed pH, DIC relaxes exponentially towards C*/alpha0 at rate kLa * alpha0,
    so the exact solution is used: stable for any step, including a stiff,
    acidic culture where nearly all DIC is CO2.
    """
    alpha0 = co2_fraction(ph, temperature_c)
    target = params.gas.saturation_co2_mol_l(temperature_c) / alpha0
    rate_per_s = params.gas.kla_co2_per_h * alpha0 / 3600
    return (target - pool.dic_mol_l) * (1.0 - math.exp(-rate_per_s * dt_s))
