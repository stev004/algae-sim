"""The plate screen behind AutoLab's culture contract, and one whole campaign through it."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

pytest.importorskip("autonomous_lab.culture")
pytest.importorskip("pylabrobot")

from autonomous_lab.campaigns.culture_config import objective_metric_problems
from autonomous_lab.campaigns.loader import load_culture_campaign
from autonomous_lab.culture import (
    ControllerError,
    CultureControllerRegistry,
    CultureEnvironmentController,
    IntegratedCultureSensor,
    SetpointCommand,
    SteppedClock,
)
from autonomous_lab.domain.quantities import QuantityValue

from algae_sim.autolab.plate import create_plate_controller
from algae_sim.autolab.plate_campaign import CONFIG, pareto, report, run_screen
from algae_sim.autolab.sensor import od_request
from algae_sim.plate import WELLS

START = datetime(2026, 12, 1, 9, tzinfo=UTC)
MG_L = "milligram / liter"


def q(value, unit=MG_L):
    return QuantityValue(value=Decimal(str(value)), unit=unit)


def command(slot="slot-01", nitrate=None, phosphate=None, **extra):
    return SetpointCommand(
        experiment_id=uuid4(),
        run_id=uuid4(),
        reactor_id=slot,
        setpoints={"nitrate": nitrate or q(50), "phosphate": phosphate or q(5), **extra},
        protocol_hash="0" * 64,
        issued_at=START,
    )


def controller(**settings):
    clock = SteppedClock(START)
    return clock, create_plate_controller(
        controller_id="plate-1", settings={"seed": 3, **settings}, clock=clock)


def run(coro):
    return asyncio.run(coro)


class TestContract:
    def test_autolab_finds_the_adapter_and_it_meets_the_contract(self):
        ctrl = CultureControllerRegistry().create(
            "algae-sim-plate", controller_id="plate-1", settings={}, clock=SteppedClock(START))
        assert isinstance(ctrl, CultureEnvironmentController)
        assert isinstance(ctrl, IntegratedCultureSensor)

    def test_the_manifest_declares_wells_untracked_nutrients_and_dosing_metrics(self):
        _, ctrl = controller()
        manifest = run(ctrl.capability_manifest())
        assert len(manifest.reactor_ids) == 96 and "slot-96" in manifest.reactor_ids
        assert set(manifest.controlled_variables) == {"nitrate", "phosphate"}
        assert manifest.tracked_variables == ()  # dosed once: nothing to track
        nitrate = manifest.controlled_variables["nitrate"].range
        assert (nitrate.maximum.value, nitrate.resolution.value) == (Decimal(200), Decimal(5))
        assert manifest.metric_units() == {
            "final_od750": "dimensionless", "nitrogen_ug": "microgram",
            "phosphorus_ug": "microgram"}
        assert manifest.is_simulated

    def test_the_shipped_campaign_asks_only_for_metrics_the_device_produces(self):
        config = load_culture_campaign(CONFIG).config
        _, ctrl = controller(**config.execution.controller.settings)
        manifest = run(ctrl.capability_manifest())
        assert objective_metric_problems(config.objective, manifest) == []
        assert set(config.culture_design.reactor_ids) == manifest.reactor_ids
        assert set(config.parameter_space.parameters) == set(manifest.controlled_variables)
        # The t = 0 read is the device's own; AutoLab's can't be served (see the adapter).
        assert not config.culture_design.inoculation_reading

    def test_bad_settings_and_clocks_are_controller_errors(self):
        with pytest.raises(ControllerError) as bad_settings:
            create_plate_controller(controller_id="p", settings={"layout": "spiral"})
        assert bad_settings.value.code == "controller_settings_invalid"
        with pytest.raises(ControllerError) as bad_clock:
            create_plate_controller(controller_id="p", settings={}, clock=object())
        assert bad_clock.value.code == "controller_clock_invalid"


class TestSetpoints:
    def test_the_acknowledgement_carries_applied_values_and_the_well_map(self):
        _, ctrl = controller()
        # 0.062 g/L is 62 mg/L; the robot can pipette 60. 5.2 mg P/L becomes 5.
        ack = run(ctrl.apply_setpoints(command(nitrate=q("0.062", "gram / liter"),
                                               phosphate=q("5.2"))))
        assert ack.accepted
        assert ack.applied["nitrate"] == q(60) and ack.applied["phosphate"] == q(5)
        assert ack.metadata["plate"] == 1 and ack.metadata["well"] in WELLS
        assert ack.metadata["layout"] == "randomised"
        assert float(ack.metadata["nitrate_ul"]) == 12 and float(ack.metadata["medium_ul"]) == 68

    @pytest.mark.parametrize(("cmd", "code"), [
        (command(slot="slot-97"), "unknown_slot"),
        (command(ph=q(7, "dimensionless")), "unknown_variable"),
        (command(nitrate=q(30, "degree_Celsius")), "incompatible_units"),
        (command(phosphate=q(40)), "setpoint_out_of_range"),
    ])
    def test_the_device_refuses_what_it_cannot_build(self, cmd, code):
        _, ctrl = controller()
        ack = run(ctrl.apply_setpoints(cmd))
        assert not ack.accepted and ack.rejection_code == code and ack.applied is None

    def test_nutrient_is_counted_from_zero_at_the_start_of_the_hold(self):
        """AutoLab takes resource use as last telemetry minus first, so the counter must
        read zero when the hold starts and the dosed mass after the build."""
        clock, ctrl = controller()

        async def go():
            cmd = command()
            await ctrl.apply_setpoints(cmd)
            first = await ctrl.read_telemetry("slot-01")
            await clock.sleep_until(START + timedelta(hours=24))
            last = await ctrl.read_telemetry("slot-01")
            return cmd, first, last

        cmd, first, last = run(go())
        assert first.consumption == {"nitrate": q(0, "microgram"), "phosphate": q(0, "microgram")}
        assert last.consumption == {"nitrate": q(5, "microgram"),
                                    "phosphate": q("0.5", "microgram")}
        assert first.active_command_id == last.active_command_id == cmd.command_id
        assert last.applied == {"nitrate": q(50), "phosphate": q(5)} and last.measured == {}

    def test_safe_state_ends_the_hold_and_always_succeeds(self):
        clock, ctrl = controller()

        async def go():
            await ctrl.apply_setpoints(command())
            await clock.sleep_until(START + timedelta(hours=1))
            held = await ctrl.enter_safe_state("slot-01", "hold complete")
            idle = await ctrl.enter_safe_state("slot-02", "sweep")
            after = await ctrl.read_telemetry("slot-01")
            return held, idle, after

        held, idle, after = run(go())
        assert held.reached and held.detail is None
        assert idle.reached and "no well" in idle.detail
        assert after.active_command_id is None

    def test_unknown_slots_in_telemetry_are_controller_errors(self):
        _, ctrl = controller()
        with pytest.raises(ControllerError) as error:
            run(ctrl.read_telemetry("reactor-1"))
        assert error.value.code == "unknown_reactor"


class TestPlateReader:
    def test_od_comes_through_the_read_only_sensor_contract(self):
        clock, ctrl = controller()
        sensor = ctrl.culture_sensor()

        async def go():
            cmd = command()
            ack = await ctrl.apply_setpoints(cmd)
            await sensor.open()
            await sensor.self_test()
            await clock.sleep_until(START + timedelta(hours=48))
            reading = await sensor.read(od_request(cmd.experiment_id, cmd.run_id, "slot-01"))
            return ack, reading

        ack, reading = run(go())
        assert 0.3 < reading.raw_value < 3.5 and reading.metadata == {"saturated": False}
        assert reading.measured_at == START + timedelta(hours=48)
        evidence = reading.source_evidence
        assert evidence.is_mock and evidence.metadata["well"] == ack.metadata["well"]
        assert evidence.metadata["plate"] == 1


@pytest.fixture(scope="module")
def screen(tmp_path_factory):
    """The shipped campaign, run once: 72 recipes on three plates (about 8 s)."""
    return run_screen(tmp_path_factory.mktemp("plate-screen"))


class TestCampaign:
    def test_each_round_is_one_plate_built_in_one_pass(self, screen):
        assert len(screen.conditions) == 72 and screen.plates == (1, 2, 3)
        built = [e for e in screen.device_log if e["event"] == "plate_built"]
        assert [(e["plate"], e["wells"]) for e in built] == [(1, 96), (2, 96), (3, 96)]
        assert all(e["tips"] <= 192 for e in built)
        for number in screen.plates:
            conditions = screen.plate(number)
            assert len(conditions) == 24 and all(len(c.wells) == 4 for c in conditions)
            wells = [w.well for c in conditions for w in c.wells]
            assert sorted(wells) == sorted(WELLS)  # every well used exactly once

    def test_the_evidence_records_where_each_replicate_sat(self, screen):
        started = {e["plate"]: e["well_map"] for e in screen.device_log
                   if e["event"] == "plate_started"}
        for condition in screen.conditions:
            for well in condition.wells:
                assert started[well.plate][well.slot] == well.well
        # A recipe's four wells are scattered, and differently on every plate.
        first = [w.well for w in screen.conditions[0].wells]
        same_slots_next_plate = [w.well for w in screen.plate(2)[0].wells]
        assert [w.slot for w in screen.conditions[0].wells] == [
            w.slot for w in screen.plate(2)[0].wells]
        assert first != ["A1", "B1", "C1", "D1"] and first != same_slots_next_plate

    def test_nutrient_cost_is_what_the_robot_was_told_to_dose(self, screen):
        for c in screen.conditions:
            if c.usable:
                # mg/L in a 100 uL well: 0.1 ug per mg/L.
                assert c.nitrogen_ug == pytest.approx(c.nitrate_mg_l * 0.1)
                assert c.phosphorus_ug == pytest.approx(c.phosphate_mg_l * 0.1)
                assert c.nitrate_mg_l % 5 == 0 and (c.phosphate_mg_l * 2) % 1 == 0

    def test_injected_faults_fail_the_right_wells_and_the_replicate_rule_holds(self, screen):
        def well(plate, slot):
            return next(w for c in screen.plate(plate) for w in c.wells if w.slot == slot)

        def condition(plate, slot):
            return next(c for c in screen.plate(plate) if any(w.slot == slot for w in c.wells))

        missed = well(1, "slot-07")
        assert not missed.passed_qc and missed.faults == ("inoculum_out_of_range",)
        assert missed.final_od750 is None and "readings_complete" in missed.failed_checks
        assert condition(1, "slot-07").usable  # 3 of 4 wells is enough

        grazed = well(2, "slot-30")
        assert not grazed.passed_qc and grazed.faults == ()  # only the readings show it
        assert condition(2, "slot-30").usable

        lost = condition(3, "slot-50")
        assert lost.disposition == "qc_failed" and not lost.usable  # 2 of 4 is not
        failed = [w for c in screen.conditions for w in c.wells if not w.passed_qc]
        assert sorted(w.slot for w in failed) == ["slot-07", "slot-30", "slot-50", "slot-51"]
        assert sum(c.usable for c in screen.conditions) == 71

    def test_growth_rises_with_both_nutrients_and_the_reader_stays_on_scale(self, screen):
        usable = [c for c in screen.conditions if c.usable]
        starved = [c.final_od750 for c in usable if c.nitrate_mg_l <= 10 or c.phosphate_mg_l <= 1]
        fed = [c.final_od750 for c in usable if c.nitrate_mg_l >= 100 and c.phosphate_mg_l >= 7]
        assert starved and fed and max(starved) < min(fed)
        assert max(c.final_od750 for c in usable) < 3.5
        assert "no_sensor_saturation" not in {
            check for c in screen.conditions for w in c.wells for check in w.failed_checks}

    def test_the_report_says_what_happened_and_claims_no_winner(self, screen):
        text = report(screen)
        assert "plate 3: 24 recipes in 96 wells, built in one pass" in text
        assert "slot-07 in well" in text and "recipe 60 not used: qc_failed" in text
        assert 1 < len(pareto(screen.conditions)) <= 71
        assert "no single winner" in text

    def test_the_campaign_is_reproducible(self, screen, tmp_path):
        again = run_screen(tmp_path)
        assert [(c.nitrate_mg_l, c.phosphate_mg_l, c.final_od750) for c in again.conditions] == [
            (c.nitrate_mg_l, c.phosphate_mg_l, c.final_od750) for c in screen.conditions]
        assert [w.well for c in again.conditions for w in c.wells] == [
            w.well for c in screen.conditions for w in c.wells]


def test_the_policy_file_matches_the_device_step_sizes():
    import yaml

    policy = yaml.safe_load((Path(CONFIG).parent / "plate-policy.yaml").read_text())
    limits = policy["setpoint_limits"]
    assert limits["nitrate"]["resolution"]["value"] == 5
    assert limits["phosphate"]["resolution"]["value"] == 0.5
