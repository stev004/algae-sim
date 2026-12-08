"""Inorganic-carbon supply: chemistry, carbon bookkeeping, limitation, off-by-default."""

import math
from dataclasses import replace

import pytest

from algae_sim.carbon_supply import (
    CarbonPool,
    CarbonSupplyParams,
    GasExchange,
    carbonate_constants,
    co2_fraction,
    transfer_mol_l,
)
from algae_sim.growth import GrowthParams
from algae_sim.reactor import Reactor, ReactorConfig, run_batch

SUPPLY = CarbonSupplyParams()


def air_culture(**kw) -> ReactorConfig:
    """Air-sparged, pH held by titrant: carbon arrives only through the gas."""
    base = dict(carbon_supply=SUPPLY, ph_control="titrant", ph_setpoint=7.25,
                start_temperature_c=25.0, temperature_setpoint_c=25.0, ambient_c=25.0,
                batch_hours=48.0)
    return ReactorConfig(**{**base, **kw})


def total_carbon_mol_l(reactor: Reactor) -> float:
    """DIC plus carbon held in biomass, as mol CO2 per litre."""
    return (reactor.carbon_pool.dic_mol_l
            + reactor.true_biomass_g_per_l * SUPPLY.mol_co2_per_g_biomass())


class TestChemistry:
    def test_constants_match_plummer_and_busenberg_at_25c(self):
        k_h, k1, k2 = carbonate_constants(25.0)
        assert k_h == pytest.approx(0.0340, abs=2e-4)
        assert k1 == pytest.approx(10**-6.352, rel=0.01)
        assert k2 == pytest.approx(10**-10.329, rel=0.01)

    def test_half_the_dic_is_co2_at_pk1(self):
        _, k1, _ = carbonate_constants(25.0)
        assert co2_fraction(-math.log10(k1), 25.0) == pytest.approx(0.5, abs=1e-3)

    def test_warm_water_holds_less_co2(self):
        air = GasExchange()
        assert air.saturation_co2_mol_l(25.0) == pytest.approx(14.3e-6, rel=0.01)
        assert air.saturation_co2_mol_l(32.0) < air.saturation_co2_mol_l(18.0)

    def test_a_pool_at_equilibrium_exchanges_nothing_and_an_excess_degasses(self):
        pool = CarbonPool.at_start(SUPPLY, ph=7.25, temperature_c=25.0)
        assert transfer_mol_l(pool, SUPPLY, ph=7.25, temperature_c=25.0, dt_s=10) == (
            pytest.approx(0.0, abs=1e-15))
        rich = CarbonPool(5.95e-3)
        assert transfer_mol_l(rich, SUPPLY, ph=7.25, temperature_c=25.0, dt_s=10) < 0

    def test_transfer_never_overshoots_equilibrium_even_with_a_huge_step(self):
        pool = CarbonPool(0.0)
        target = CarbonPool.at_start(SUPPLY, ph=5.0, temperature_c=25.0).dic_mol_l
        gained = transfer_mol_l(pool, SUPPLY, ph=5.0, temperature_c=25.0, dt_s=1e7)
        assert gained == pytest.approx(target)


class TestBookkeeping:
    def test_carbon_changes_only_by_gas_transfer(self):
        reactor = Reactor(air_culture(medium_dic_mmol_l=5.95))
        start = total_carbon_mol_l(reactor)
        for _ in range(24 * 360):
            reactor.step()
            assert reactor.carbon_pool.dic_mol_l >= 0
        assert total_carbon_mol_l(reactor) - reactor.co2_transferred_mol_l == (
            pytest.approx(start, rel=1e-9))

    def test_dosed_co2_is_counted_too(self):
        reactor = Reactor(ReactorConfig(carbon_supply=SUPPLY, batch_hours=24.0))
        start = total_carbon_mol_l(reactor)
        reactor.run()
        dosed = reactor.co2_dosed_g / 44.01 / reactor.config.carbon.volume_l
        assert dosed > 0
        assert total_carbon_mol_l(reactor) - reactor.co2_transferred_mol_l - dosed == (
            pytest.approx(start, rel=1e-9))

    def test_a_sealed_culture_can_only_fix_the_carbon_it_started_with(self):
        sealed = replace(SUPPLY, gas=GasExchange(kla_co2_per_h=0.0))
        reactor = Reactor(air_culture(carbon_supply=sealed, medium_dic_mmol_l=1.0))
        start = total_carbon_mol_l(reactor)
        reactor.run()
        ceiling = start / SUPPLY.mol_co2_per_g_biomass()
        assert reactor.true_biomass_g_per_l <= ceiling
        assert reactor.carbon_pool.dic_mol_l < 0.01e-3  # used up


class TestLimitation:
    def test_more_gas_transfer_means_more_growth_in_air(self):
        def grown(kla: float) -> float:
            supply = replace(SUPPLY, gas=GasExchange(kla_co2_per_h=kla))
            return run_batch(air_culture(carbon_supply=supply, start_biomass_g_per_l=0.3,
                                         light_umol_m2_s=300.0)).final_true_biomass_g_per_l
        assert grown(2.0) < grown(9.0) < grown(40.0)

    def test_carbon_limited_growth_cannot_beat_the_transfer_ceiling(self):
        """With CO2(aq) at zero, the gas supplies at most kLa * C*; growth can't exceed that."""
        config = air_culture(start_biomass_g_per_l=0.5, light_umol_m2_s=400.0,
                             growth=replace(GrowthParams(), basal_loss_per_h=0.0))
        result = run_batch(config)
        hours = config.batch_hours
        c_star = SUPPLY.gas.saturation_co2_mol_l(25.0)
        start_dic = c_star / co2_fraction(7.25, 25.0)
        ceiling = (SUPPLY.gas.kla_co2_per_h * c_star * hours + start_dic) / (
            SUPPLY.mol_co2_per_g_biomass())
        assert result.final_true_biomass_g_per_l - 0.5 <= ceiling

    def test_co2_enriched_gas_removes_the_limit(self):
        rich = replace(SUPPLY, gas=GasExchange(kla_co2_per_h=40.0, gas_co2_ppm=50_000))
        unlimited = run_batch(air_culture(carbon_supply=None)).final_true_biomass_g_per_l
        enriched = run_batch(air_culture(carbon_supply=rich)).final_true_biomass_g_per_l
        in_air = run_batch(air_culture()).final_true_biomass_g_per_l
        assert enriched == pytest.approx(unlimited, rel=0.02)
        assert in_air < enriched

    def test_a_dim_light_limited_culture_is_barely_slowed_by_carbon(self):
        """Carbon caps light layer by layer instead of multiplying it."""
        dim = dict(light_umol_m2_s=10.0, start_biomass_g_per_l=0.05, batch_hours=24.0)
        unlimited = run_batch(air_culture(carbon_supply=None, **dim)).final_true_biomass_g_per_l
        limited = run_batch(air_culture(**dim)).final_true_biomass_g_per_l
        assert limited == pytest.approx(unlimited, rel=0.01)

    def test_with_co2_dosing_supply_comes_from_the_valve(self):
        dosed = run_batch(ReactorConfig(carbon_supply=SUPPLY))
        plain = run_batch(ReactorConfig())
        assert dosed.co2_g > 0
        assert dosed.final_true_biomass_g_per_l == pytest.approx(
            plain.final_true_biomass_g_per_l, rel=0.02)


class TestPhControl:
    def test_titrant_holds_the_setpoint_and_never_opens_the_valve(self):
        reactor = Reactor(air_culture(start_biomass_g_per_l=0.5))
        for _ in range(3600):
            reactor.step()
            assert reactor.true_ph == 7.25 and not reactor.last_valve_open
        assert reactor.co2_dosed_g == 0.0

    def test_without_control_photosynthesis_pushes_ph_up(self):
        reactor = Reactor(ReactorConfig(ph_control="none", start_biomass_g_per_l=0.5))
        reactor.run()
        assert reactor.true_ph > 7.5 and reactor.co2_dosed_g == 0.0

    def test_unknown_modes_are_refused(self):
        with pytest.raises(ValueError):
            ReactorConfig(ph_control="acid")


def test_off_by_default():
    """Carbon supply is opt-in; the pinned default values live in test_nutrients.py."""
    config = ReactorConfig()
    assert config.carbon_supply is None and config.ph_control == "co2"
    assert Reactor(config).carbon_pool is None


def test_the_checks_null_is_the_registered_nutrient_model():
    """validation_carbon's null must reproduce validation_nutrients exactly."""
    from algae_sim import validation_carbon, validation_nutrients
    from algae_sim.nutrients import NutrientParams

    ours = validation_carbon.simulate("E10", None)
    registered = validation_nutrients.simulate("E10", NutrientParams())
    assert ours.model_g_per_l == registered.model_g_per_l
