"""Check the nutrient model against Pinto 2026's N:P runs, by rules fixed in advance.

    uv run python -m algae_sim.validation_nutrients

The rules and the null baseline are in docs/validation-nutrients.md, committed
before this ran. Pinto varied nitrate to set the molar N:P ratio and held
phosphate at about 10 mg P/L (45 mg KH2PO4/L), so each run's nitrate follows
from its ratio. Same dataset as docs/validation.md: not independent.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from algae_sim.growth import GrowthParams
from algae_sim.nutrients import NutrientParams
from algae_sim.reactor import Reactor, ReactorConfig
from algae_sim.validation import DAYS, LIGHT_UMOL_M2_S, PH, PINTO_2026, TOLERANCE

N_G_MOL, P_G_MOL = 14.007, 30.974
PHOSPHORUS_MG_L = 45 / 136.09 * P_G_MOL  # 45 mg/L KH2PO4: 10.24 mg P/L
CENTRE = ("E1", "E2", "E11", "E12")  # N:P 9 at 25 °C, where removal was measured


def nitrogen_mg_l(n_to_p: float) -> float:
    """Nitrate N for a molar N:P ratio at Pinto's fixed phosphate."""
    return n_to_p * PHOSPHORUS_MG_L / P_G_MOL * N_G_MOL


@dataclass(frozen=True, slots=True)
class NutrientRun:
    run: str
    n_to_p: float
    measured_g_per_l: tuple[float, ...]
    model_g_per_l: tuple[float, ...]
    nitrate_removed: float  # fraction, by the last day
    phosphate_removed: float

    @property
    def early_rate_ratio(self) -> float:
        model = math.log(self.model_g_per_l[1] / self.model_g_per_l[0])
        measured = math.log(self.measured_g_per_l[1] / self.measured_g_per_l[0])
        return model / measured


def simulate(run: str, params: NutrientParams | None) -> NutrientRun:
    temperature, n_to_p, measured_mg = PINTO_2026[run]
    measured = tuple(x / 1000 for x in measured_mg)
    nitrogen = nitrogen_mg_l(n_to_p)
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
        nutrients=params,
        nitrogen_mg_l=nitrogen,
        phosphorus_mg_l=PHOSPHORUS_MG_L,
    ))
    result = reactor.run()
    by_hour = {round(s.elapsed_s / 3600): s.true_biomass_g_per_l for s in result.telemetry}
    model = (measured[0], *(by_hour[d * 24] for d in DAYS[1:]))
    state = reactor.nutrients
    return NutrientRun(
        run, n_to_p, measured, model,
        nitrate_removed=0.0 if state is None else 1 - state.nitrogen_mg_l / nitrogen,
        phosphate_removed=0.0 if state is None else 1 - state.phosphorus_mg_l / PHOSPHORUS_MG_L,
    )


@dataclass(frozen=True, slots=True)
class Verdict:
    a_nitrate: bool
    b_phosphate: bool
    c_ratio: float
    c_passes: bool
    d_passing: int
    d_baseline: int

    @property
    def d_passes(self) -> bool:
        return self.d_passing >= self.d_baseline


def judge(runs: dict[str, NutrientRun], null: dict[str, NutrientRun]) -> Verdict:
    """Apply the pre-registered rules (docs/validation-nutrients.md)."""
    ratio = runs["E9"].model_g_per_l[3] / runs["E10"].model_g_per_l[3]
    return Verdict(
        a_nitrate=all(0.90 <= runs[r].nitrate_removed <= 1.0 for r in CENTRE),
        b_phosphate=all(runs[r].phosphate_removed >= 0.90 for r in CENTRE),
        c_ratio=ratio,
        c_passes=0.89 <= ratio <= 1.20,
        d_passing=sum(abs(r.early_rate_ratio - 1) <= TOLERANCE for r in runs.values()),
        d_baseline=sum(abs(r.early_rate_ratio - 1) <= TOLERANCE for r in null.values()),
    )


def main() -> None:
    params = NutrientParams()
    runs = {run: simulate(run, params) for run in PINTO_2026}
    null = {run: simulate(run, None) for run in PINTO_2026}
    print("run   N:P   N mg/L  day-14 g/L meas / nutrient / null   NO3 removed  PO4 removed")
    for name, r in runs.items():
        print(f"{name:4} {r.n_to_p:5.1f}  {nitrogen_mg_l(r.n_to_p):6.1f}   "
              f"{r.measured_g_per_l[3]:.2f} / {r.model_g_per_l[3]:.2f} / "
              f"{null[name].model_g_per_l[3]:.2f}        "
              f"{r.nitrate_removed:6.1%}      {r.phosphate_removed:6.1%}")
    v = judge(runs, null)
    measured = runs["E9"].measured_g_per_l[3] / runs["E10"].measured_g_per_l[3]
    print(f"\nA nitrate removal 90-100% at N:P 9:   {'PASS' if v.a_nitrate else 'FAIL'}")
    print(f"B phosphate removal >= 90% at N:P 9:  {'PASS' if v.b_phosphate else 'FAIL'}")
    print(f"C day-14 E9/E10 {v.c_ratio:.2f} (measured {measured:.2f}, "
          f"null {null['E9'].model_g_per_l[3] / null['E10'].model_g_per_l[3]:.2f}): "
          f"{'PASS' if v.c_passes else 'FAIL'}")
    print(f"D early growth within +/-{TOLERANCE:.0%}: {v.d_passing} of 12 "
          f"(null {v.d_baseline}): {'PASS' if v.d_passes else 'FAIL'}")
    def late(rs: dict[str, NutrientRun]) -> float:
        return statistics.median(r.model_g_per_l[3] / r.measured_g_per_l[3] for r in rs.values())

    print(f"median day-14 ratio model/measured: {late(runs):.2f}x (null {late(null):.2f}x)")


if __name__ == "__main__":
    main()
