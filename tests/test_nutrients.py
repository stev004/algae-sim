"""Nitrogen and phosphorus limitation (Droop): bookkeeping, limits, and off-by-default."""

from dataclasses import replace

import pytest

from algae_sim.growth import GrowthParams
from algae_sim.nutrients import NutrientKinetics, NutrientParams, NutrientState, step_nutrients
from algae_sim.reactor import Reactor, ReactorConfig, run_batch

N = NutrientKinetics(quota_min=0.02, quota_max=0.10, uptake_max_per_h=0.01,
                     half_saturation_mg_l=1.0)
PARAMS = NutrientParams()


def culture(**kw) -> ReactorConfig:
    base = dict(nutrients=PARAMS, nitrogen_mg_l=40.0, phosphorus_mg_l=10.0, batch_hours=96.0)
    return ReactorConfig(**{**base, **kw})


def element_total(reactor: Reactor, element: str) -> float:
    """mg of the element per litre, in the medium plus in the cells."""
    state = reactor.nutrients
    return getattr(state, f"{element}_mg_l") + 1000 * (
        getattr(state, f"{element}_quota") * reactor.true_biomass_g_per_l
    )


class TestKinetics:
    def test_growth_factor_runs_from_zero_at_min_quota_to_one_when_full(self):
        assert N.growth_factor(0.02) == 0.0
        assert N.growth_factor(0.10) == pytest.approx(1.0)
        assert 0 < N.growth_factor(0.05) < 1

    def test_a_full_cell_takes_up_nothing_and_an_empty_medium_gives_nothing(self):
        assert N.uptake_per_h(40.0, 0.10) == 0.0
        assert N.uptake_per_h(0.0, 0.03) == 0.0
        assert N.uptake_per_h(40.0, 0.03) > N.uptake_per_h(40.0, 0.09) > 0

    def test_uptake_is_half_speed_at_the_half_saturation_concentration(self):
        assert N.uptake_per_h(1.0, 0.02) == pytest.approx(0.5 * N.uptake_per_h(1e9, 0.02))

    def test_bad_parameters_are_refused(self):
        with pytest.raises(ValueError):
            NutrientKinetics(0.1, 0.05, 0.01, 1.0)


class TestBookkeeping:
    def test_growth_conserves_each_element_without_death(self):  # basal loss off
        growth = replace(GrowthParams(), basal_loss_per_h=0.0)
        reactor = Reactor(culture(growth=growth))
        before = {e: element_total(reactor, e) for e in ("nitrogen", "phosphorus")}
        for _ in range(3600):  # 10 h
            reactor.step()
        for element, total in before.items():
            assert element_total(reactor, element) == pytest.approx(total, rel=1e-9)

    def test_the_medium_never_goes_negative_and_quotas_stay_in_range(self):
        reactor = Reactor(culture(nitrogen_mg_l=2.0))
        for _ in range(96 * 360):
            reactor.step()
            s = reactor.nutrients
            assert s.nitrogen_mg_l >= 0 and s.phosphorus_mg_l >= 0
            assert 0 < s.nitrogen_quota <= PARAMS.nitrogen.quota_max + 1e-12

    def test_cells_dying_take_their_quota_with_them(self):
        state = NutrientState(nitrogen_mg_l=0.0, phosphorus_mg_l=0.0,
                              nitrogen_quota=0.05, phosphorus_quota=0.01)
        step_nutrients(state, PARAMS, biomass_before_g_l=1.0, biomass_after_g_l=0.9,
                       dt_s=10, died_g_l=0.1)
        assert state.nitrogen_quota == pytest.approx(0.05)  # survivors unchanged

    def test_respiration_keeps_nutrients_in_the_cells(self):
        # Maintenance burns carbon: dry weight falls, the N stays, so the quota rises.
        state = NutrientState(nitrogen_mg_l=0.0, phosphorus_mg_l=0.0,
                              nitrogen_quota=0.05, phosphorus_quota=0.01)
        step_nutrients(state, PARAMS, biomass_before_g_l=1.0, biomass_after_g_l=0.99, dt_s=10)
        assert state.nitrogen_quota == pytest.approx(0.05 / 0.99)

    def test_growth_and_death_in_one_step_are_counted_separately(self):
        # Net +0.05 g/L, made of 0.1 grown and 0.05 died: the dead take 0.05 x quota.
        state = NutrientState(nitrogen_mg_l=0.0, phosphorus_mg_l=0.0,
                              nitrogen_quota=0.06, phosphorus_quota=0.01)
        step_nutrients(state, PARAMS, biomass_before_g_l=1.0, biomass_after_g_l=1.05,
                       dt_s=10, died_g_l=0.05)
        assert state.nitrogen_quota == pytest.approx(0.06 * 0.95 / 1.05)

    def test_a_long_step_never_fills_a_cell_past_its_maximum(self):
        # Phosphorus uptake is fast enough to overshoot in one step longer than about
        # 300 s (the plate's step); it must stop exactly at the cell's capacity.
        state = NutrientState(nitrogen_mg_l=0.0, phosphorus_mg_l=100.0,
                              nitrogen_quota=0.06, phosphorus_quota=0.003)
        step_nutrients(state, PARAMS, biomass_before_g_l=1.0, biomass_after_g_l=1.0,
                       dt_s=1600)
        assert state.phosphorus_quota == pytest.approx(PARAMS.phosphorus.quota_max)
        assert state.phosphorus_mg_l == pytest.approx(100.0 - 1000 * (0.026 - 0.003))


class TestLimitation:
    def test_less_nitrogen_means_less_final_biomass(self):
        low = run_batch(culture(nitrogen_mg_l=2.0)).final_true_biomass_g_per_l
        high = run_batch(culture(nitrogen_mg_l=200.0)).final_true_biomass_g_per_l
        assert low < high

    def test_the_scarcer_nutrient_limits_growth(self):
        p_starved = run_batch(culture(phosphorus_mg_l=0.05)).final_true_biomass_g_per_l
        replete = run_batch(culture()).final_true_biomass_g_per_l
        assert p_starved < replete

    def test_a_starved_inoculum_lags_a_replete_one(self):
        starved = culture(nitrogen_mg_l=0.0, inoculum_nitrogen_quota=0.03, batch_hours=24.0)
        full = culture(nitrogen_mg_l=0.0, batch_hours=24.0)
        assert (run_batch(starved).final_true_biomass_g_per_l
                < run_batch(full).final_true_biomass_g_per_l)

    def test_cultures_keep_growing_on_stored_nitrogen_after_the_medium_is_empty(self):
        reactor = Reactor(culture(nitrogen_mg_l=5.0))
        while reactor.nutrients.nitrogen_mg_l > 0.01 and reactor.elapsed_s < 96 * 3600:
            reactor.step()
        at_empty = reactor.true_biomass_g_per_l
        for _ in range(12 * 360):
            reactor.step()
        assert reactor.true_biomass_g_per_l > at_empty


def test_off_by_default_the_original_model_runs_unchanged():
    """Values recorded from the code before nutrients existed (2026-12-08).

    Every published number sits on this path; scripts/check_reproduction.py
    checks the full benchmark evidence byte for byte as well.
    """
    config = ReactorConfig(batch_hours=36.0)
    assert config.nutrients is None and Reactor(config).nutrients is None
    result = run_batch(config)
    assert result.final_true_biomass_g_per_l == 0.3489179071542748
    assert result.co2_g == 10.552777777778788
    assert result.final_od750 == 1.108
