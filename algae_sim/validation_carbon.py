"""Check whether carbon supply explains Pinto 2026's growth cap, by rules fixed in advance.

    uv run python -m algae_sim.validation_carbon

Rules, null and conditions: docs/validation-carbon.md, committed before this
module existed. The model under test is the nutrient model plus air-only carbon
supply; its null is the nutrient model as registered. Same 12 runs as
docs/validation.md and docs/validation-nutrients.md: not independent.

The kLa sweep at the end is a diagnostic, reported after the verdict. It is
never used to choose the kLa the verdict is based on.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from algae_sim.carbon_supply import CarbonSupplyParams, GasExchange
from algae_sim.growth import GrowthParams, shaded_light_factor
from algae_sim.nutrients import NutrientParams
from algae_sim.reactor import Reactor, ReactorConfig
from algae_sim.validation import DAYS, LIGHT_UMOL_M2_S, PH, PINTO_2026, TOLERANCE
from algae_sim.validation_nutrients import PHOSPHORUS_MG_L, nitrogen_mg_l

NAHCO3_MG_L = 500.0  # Pinto's modified OECD medium
MEDIUM_DIC_MMOL_L = NAHCO3_MG_L / 84.007  # 5.95 mM
KLA_RANGE_PER_H = (4.5, 9.0, 18.0)  # docs/model.md, "Carbon supply"
LATE_TOLERANCE = 0.20


@dataclass(frozen=True, slots=True)
class CarbonRun:
    run: str
    measured_g_per_l: tuple[float, ...]
    model_g_per_l: tuple[float, ...]
    # Mean over days 7-14 of growth achieved / growth light alone would allow
    # (1 = carbon not limiting). None when carbon supply is off.
    carbon_share_late: float | None

    @property
    def early_rate_ratio(self) -> float:
        model = math.log(self.model_g_per_l[1] / self.model_g_per_l[0])
        measured = math.log(self.measured_g_per_l[1] / self.measured_g_per_l[0])
        return model / measured

    @property
    def late_ratio(self) -> float:
        return self.model_g_per_l[3] / self.measured_g_per_l[3]


def simulate(run: str, supply: CarbonSupplyParams | None,
             nutrients: NutrientParams | None = None) -> CarbonRun:
    nutrients = NutrientParams() if nutrients is None else nutrients
    temperature, n_to_p, measured_mg = PINTO_2026[run]
    measured = tuple(x / 1000 for x in measured_mg)
    reactor = Reactor(ReactorConfig(
        temperature_setpoint_c=temperature,
        light_umol_m2_s=LIGHT_UMOL_M2_S,
        ph_setpoint=PH,
        batch_hours=DAYS[-1] * 24,
        ambient_c=15.0,
        start_temperature_c=temperature,
        start_biomass_g_per_l=measured[0],
        telemetry_interval_s=3600,
        growth=GrowthParams(),
        nutrients=nutrients,
        nitrogen_mg_l=nitrogen_mg_l(n_to_p),
        phosphorus_mg_l=PHOSPHORUS_MG_L,
        carbon_supply=supply,
        medium_dic_mmol_l=None if supply is None else MEDIUM_DIC_MMOL_L,
        # The registered null ran with the reactor's CO2 dosing; keep it identical.
        ph_control="co2" if supply is None else "titrant",
    ))
    steps_per_hour = round(3600 / reactor.config.dt_s)
    by_hour = {0: reactor.true_biomass_g_per_l}
    shares = []
    for hour in range(1, DAYS[-1] * 24 + 1):
        for _ in range(steps_per_hour):
            reactor.step()
        by_hour[hour] = reactor.true_biomass_g_per_l
        if supply is not None and hour > DAYS[2] * 24:
            shares.append(_carbon_share(reactor, supply))
    model = tuple(by_hour[d * 24] for d in DAYS)
    return CarbonRun(run, measured, model, sum(shares) / len(shares) if shares else None)


def _carbon_share(reactor: Reactor, supply: CarbonSupplyParams) -> float:
    """Light response with the carbon cap over without it, at the current state."""
    cfg = reactor.config
    x, light = reactor.true_biomass_g_per_l, cfg.light_umol_m2_s
    cap = reactor.carbon_pool.growth_factor(supply, reactor.true_ph, reactor.true_temperature_c)
    free = shaded_light_factor(light, x, cfg.growth)
    return shaded_light_factor(light, x, cfg.growth, cap) / free


@dataclass(frozen=True, slots=True)
class Verdict:
    c_ratio: float
    e10_g_per_l: float
    d_passing: int
    f_passing: int

    @property
    def c_passes(self) -> bool:
        return 0.89 <= self.c_ratio <= 1.20

    @property
    def e_passes(self) -> bool:
        return 0.714 <= self.e10_g_per_l <= 0.966

    @property
    def d_passes(self) -> bool:
        return self.d_passing >= 10

    @property
    def f_passes(self) -> bool:
        return self.f_passing >= 6

    @property
    def plausible(self) -> bool:
        """The pre-registered bar for calling carbon supply a plausible explanation."""
        return self.c_passes and self.e_passes and self.d_passes and self.f_passes


def judge(runs: dict[str, CarbonRun]) -> Verdict:
    """Apply the pre-registered rules (docs/validation-carbon.md)."""
    return Verdict(
        c_ratio=runs["E9"].model_g_per_l[3] / runs["E10"].model_g_per_l[3],
        e10_g_per_l=runs["E10"].model_g_per_l[3],
        d_passing=sum(abs(r.early_rate_ratio - 1) <= TOLERANCE for r in runs.values()),
        f_passing=sum(abs(r.late_ratio - 1) <= LATE_TOLERANCE for r in runs.values()),
    )


def _verdict_lines(v: Verdict) -> list[str]:
    def mark(ok: bool) -> str:
        return "PASS" if ok else "FAIL"

    return [
        f"C day-14 E9/E10 {v.c_ratio:.2f} (rule 0.89-1.20): {mark(v.c_passes)}",
        f"E E10 day-14 {v.e10_g_per_l:.3f} g/L (rule 0.714-0.966): {mark(v.e_passes)}",
        f"D early growth within +/-30%: {v.d_passing} of 12 (rule >= 10): {mark(v.d_passes)}",
        f"F day-14 within +/-20%: {v.f_passing} of 12 (rule >= 6): {mark(v.f_passes)}",
    ]


def main() -> None:
    supply = CarbonSupplyParams()
    runs = {run: simulate(run, supply) for run in PINTO_2026}
    null = {run: simulate(run, None) for run in PINTO_2026}
    print(f"kLa(CO2) {supply.gas.kla_co2_per_h} /h, air {supply.gas.gas_co2_ppm:.0f} ppm, "
          f"medium DIC {MEDIUM_DIC_MMOL_L:.2f} mM, pH {PH} held by titrant\n")
    print("run   T  N:P   day-14 g/L meas / carbon / null   early ratio   "
          "days 7-14 share of light-limited growth")
    for name, r in runs.items():
        temperature, n_to_p, _ = PINTO_2026[name]
        print(f"{name:4} {temperature:3.0f} {n_to_p:5.1f}   {r.measured_g_per_l[3]:.2f} / "
              f"{r.model_g_per_l[3]:.2f} / {null[name].model_g_per_l[3]:.2f}           "
              f"{r.early_rate_ratio:4.2f}        {r.carbon_share_late:.2f}")
    v = judge(runs)
    print("\nPre-registered verdict (null = nutrient model):")
    for line in _verdict_lines(v):
        print("  " + line)
    print(f"  carbon supply a plausible explanation of the cap: {'yes' if v.plausible else 'no'}")
    print("  null: " + "; ".join(line.split(" (")[0] for line in _verdict_lines(judge(null))))

    print("\nDIAGNOSTICS (after the verdict, not part of the test)")
    print("E10 growth per interval, mg/L/day (days 0-4, 4-7, 7-14): measured / carbon / null")
    for label, r in (("measured", runs["E10"]), ("carbon", runs["E10"]), ("null", null["E10"])):
        x = r.measured_g_per_l if label == "measured" else r.model_g_per_l
        rates = [(x[i + 1] - x[i]) * 1000 / (DAYS[i + 1] - DAYS[i]) for i in range(3)]
        print(f"  {label:8} " + "  ".join(f"{rate:5.0f}" for rate in rates))
    print("kLa sweep across the literature range (C ratio, E10 g/L, D, F):")
    for kla in KLA_RANGE_PER_H:
        swept = replace(supply, gas=GasExchange(kla_co2_per_h=kla))
        s = judge({run: simulate(run, swept) for run in PINTO_2026})
        print(f"  kLa {kla:4.1f} /h: C {s.c_ratio:.2f}  E10 {s.e10_g_per_l:.3f}  "
              f"D {s.d_passing}/12  F {s.f_passing}/12  all pass: {s.plausible}")


if __name__ == "__main__":
    main()
