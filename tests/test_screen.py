"""The plate screen device (optional ``lab`` extra): queueing, one-pass builds, layouts,
the device's own t = 0 read, and what a client can and can't see."""

import asyncio
import statistics
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("pylabrobot")

from algae_sim.lab.screen import PlateScreen, ScreenError, ScreenSettings
from algae_sim.plate import WELLS, is_edge

T0 = datetime(2026, 12, 1, 9, tzinfo=UTC)
LATER = T0 + timedelta(hours=72)


def run(coro):
    return asyncio.run(coro)


def fill(device: PlateScreen, at: datetime = T0, nitrate: float = 50.0, phosphate: float = 5.0,
         slots=None, tag: str = "c"):
    """Queue one recipe in every slot (or ``slots``); every command must be accepted."""
    acks = [device.queue(slot, f"{tag}-{slot}", {"nitrate": nitrate, "phosphate": phosphate}, at)
            for slot in (slots or device.settings.slot_ids)]
    assert all(a.accepted for a in acks), [a.rejection_message for a in acks if not a.accepted]
    return acks


class TestQueueing:
    def test_applied_is_what_the_robot_can_pipette(self):
        device = PlateScreen(ScreenSettings(seed=1))
        # One step of nitrate stock is 5 mg N/L in the well; 12 isn't reachable.
        ack = device.queue("slot-01", "c1", {"nitrate": 12.0, "phosphate": 0.7}, T0)
        assert ack.accepted
        assert ack.applied == {"nitrate": pytest.approx(10.0), "phosphate": pytest.approx(0.5)}
        assert ack.volumes_ul["nitrate"] == 2.0 and ack.volumes_ul["phosphate"] == 1.0
        assert sum(ack.volumes_ul.values()) == pytest.approx(100.0)  # medium makes up the rest
        assert ack.plate == 1 and ack.well in WELLS

    @pytest.mark.parametrize(("slot", "setpoints", "code"), [
        ("slot-99", {"nitrate": 10.0, "phosphate": 1.0}, "unknown_slot"),
        ("slot-01", {"nitrate": 10.0}, "unknown_variable"),
        ("slot-01", {"nitrate": 10.0, "phosphate": 1.0, "ph": 7.0}, "unknown_variable"),
        ("slot-01", {"nitrate": 250.0, "phosphate": 1.0}, "setpoint_out_of_range"),
        ("slot-01", {"nitrate": 10.0, "phosphate": -1.0}, "setpoint_out_of_range"),
    ])
    def test_bad_commands_are_refused_and_queue_nothing(self, slot, setpoints, code):
        device = PlateScreen()
        ack = device.queue(slot, "c1", setpoints, T0)
        assert not ack.accepted and ack.rejection_code == code and ack.applied is None
        assert not device.plates or not device.plates[0].wells

    def test_a_slot_takes_one_well_per_plate(self):
        device = PlateScreen()
        fill(device, slots=["slot-01"])
        again = device.queue("slot-01", "c2", {"nitrate": 10.0, "phosphate": 1.0}, T0)
        assert again.rejection_code == "slot_in_use"

    def test_preflight_runs_at_the_door_against_everything_queued(self):
        # 2 mL of medium on top of 5 mL dead volume: enough for the first well, not for many.
        device = PlateScreen(ScreenSettings(medium_loaded_ul=5_000 + 400))
        acks = [device.queue(s, f"c-{s}", {"nitrate": 0.0, "phosphate": 0.0}, T0)
                for s in device.settings.slot_ids[:8]]
        assert [a.accepted for a in acks] == [True] * 4 + [False] * 4  # 90 uL of medium each
        assert acks[4].rejection_code == "preflight_failed"
        assert "medium" in acks[4].rejection_message
        assert len(device.plates[0].wells) == 4  # the refused wells never joined the build

    def test_settings_refuse_unknown_keys_and_impossible_plates(self):
        with pytest.raises(ScreenError, match="unknown plate screen settings"):
            ScreenSettings.from_mapping({"sed": 3})
        with pytest.raises(ScreenError, match="no room for medium"):
            ScreenSettings(maximum_nitrate_mg_l=450.0)
        with pytest.raises(ScreenError, match="unknown slots"):
            ScreenSettings.from_mapping({"missed_aspirations": {1: ["slot-97"]}})
        assert ScreenSettings.from_mapping(
            {"contaminated": {"2": ["slot-30"]}}).contaminated == {2: ("slot-30",)}


class TestOnePassBuild:
    def test_a_full_plate_is_built_a_few_seconds_after_its_last_slot_is_filled(self):
        device = PlateScreen(ScreenSettings(seed=2))
        fill(device)
        # Inside the settle time the counters still read zero, so a client that
        # measures use from the start of the hold gets its zero.
        before = run(device.telemetry("slot-96", T0 + timedelta(seconds=4)))
        assert before.dosed_ug == {"nitrate": 0.0, "phosphate": 0.0}
        assert run(device.read_od("slot-01", T0 + timedelta(seconds=4))) is None
        assert not any(e["event"] == "plate_built" for e in device.log)

        after = run(device.telemetry("slot-01", T0 + timedelta(seconds=5)))
        # 10 uL of 500 mg N/L is 5 ug; 10 uL of 50 mg P/L is 0.5 ug.
        assert after.dosed_ug == {"nitrate": pytest.approx(5.0), "phosphate": pytest.approx(0.5)}
        built = [e for e in device.log if e["event"] == "plate_built"]
        assert len(built) == 1 and built[0]["wells"] == 96
        assert built[0]["at"] == T0 + timedelta(seconds=5)
        assert built[0]["tips"] <= device.settings.tip_racks * 96

    def test_a_part_plate_waits_for_a_long_quiet_period_and_a_slow_client_does_not_split_it(self):
        device = PlateScreen(ScreenSettings(seed=2))
        slots = device.settings.slot_ids
        fill(device, slots=slots[:4])
        # Nine minutes later the plate still isn't full, so it's still open: a
        # client that is slow between commands gets all its wells onto one plate.
        nine_minutes = T0 + timedelta(minutes=9)
        run(device.advance_to(nine_minutes))
        assert not any(e["event"] == "plate_built" for e in device.log)
        late = fill(device, at=nine_minutes, slots=slots[4:8], tag="late")
        assert {a.plate for a in late} == {1}

        # The quiet period runs from the last command, not the first.
        run(device.advance_to(nine_minutes + timedelta(seconds=599)))
        assert not any(e["event"] == "plate_built" for e in device.log)
        run(device.advance_to(nine_minutes + timedelta(seconds=600)))
        built = [e for e in device.log if e["event"] == "plate_built"]
        assert len(built) == 1 and built[0]["wells"] == 8

    def test_the_settle_time_cannot_be_longer_than_the_quiet_period(self):
        with pytest.raises(ScreenError, match="full_plate_settle_s"):
            ScreenSettings(full_plate_settle_s=30.0, build_delay_s=10.0)

    def test_a_built_plate_takes_no_more_wells(self):
        device = PlateScreen()
        fill(device, slots=device.settings.slot_ids[:8])
        run(device.advance_to(T0 + timedelta(hours=1)))
        late = device.queue("slot-09", "late", {"nitrate": 10.0, "phosphate": 1.0},
                            T0 + timedelta(hours=1))
        assert late.rejection_code == "plate_already_built"

    def test_a_finished_plate_is_discarded_and_the_next_command_starts_a_new_one(self):
        device = PlateScreen(ScreenSettings(seed=3))
        first = fill(device, slots=device.settings.slot_ids[:8])
        run(device.advance_to(LATER))
        for slot in device.settings.slot_ids[:8]:
            assert run(device.finish(slot, "hold complete", LATER))
        assert not run(device.finish("slot-01", "again", LATER))  # nothing left to end
        second = fill(device, at=LATER, slots=device.settings.slot_ids[:8], tag="d")
        assert {a.plate for a in first} == {1} and {a.plate for a in second} == {2}
        events = [e["event"] for e in device.log]
        assert events == ["plate_started", "plate_built", "inoculation_read", "plate_finished",
                          "plate_started"]

    def test_dosing_counters_are_the_robots_books_not_the_truth(self):
        device = PlateScreen(ScreenSettings(seed=4))
        fill(device, nitrate=100.0, phosphate=5.0)
        sample = run(device.telemetry("slot-01", LATER))
        truth = device.plates[0].truth
        well = device.plates[0].wells["slot-01"].well
        delivered = sum(d.delivered_ul for d in truth.log
                        if d.well == well and d.stock == "nitrate")
        assert sample.dosed_ug["nitrate"] == pytest.approx(10.0)  # exactly as commanded
        assert delivered != pytest.approx(20.0, abs=1e-6)  # the pipette's error stays hidden
        assert delivered == pytest.approx(20.0, rel=0.1)


class TestLayout:
    def test_fixed_keeps_slot_order_so_whole_groups_sit_on_the_edge(self):
        device = PlateScreen(ScreenSettings(layout="fixed"))
        acks = fill(device)
        assert [a.well for a in acks[:9]] == ["A1", "B1", "C1", "D1", "E1", "F1", "G1", "H1", "A2"]
        assert all(is_edge(a.well) for a in acks[:8])  # the first two groups of four

    def test_randomised_is_a_fresh_reproducible_shuffle_for_every_plate(self):
        def maps(seed: int) -> list[dict[str, str]]:
            device = PlateScreen(ScreenSettings(seed=seed))
            out = []
            for plate in range(2):
                at = T0 + timedelta(hours=72 * plate)
                fill(device, at=at, tag=f"p{plate}")
                run(device.advance_to(at + timedelta(hours=72)))
                for slot in device.settings.slot_ids:
                    run(device.finish(slot, "done", at + timedelta(hours=72)))
            out = [e["well_map"] for e in device.log if e["event"] == "plate_started"]
            return out

        first, second = maps(seed=5)
        assert sorted(first.values()) == sorted(WELLS) == sorted(second.values())
        assert first != second  # plate 2 is shuffled again
        assert first != dict(zip(first, WELLS, strict=True))  # and isn't slot order
        assert maps(seed=5) == [first, second]  # same seed, same maps
        assert maps(seed=6)[0] != first


class TestInoculationRead:
    def test_a_missed_aspiration_raises_a_fault_on_that_well_only(self):
        device = PlateScreen(ScreenSettings(seed=7, missed_aspirations={1: ("slot-03",)}))
        fill(device, slots=device.settings.slot_ids[:8])
        missed = run(device.telemetry("slot-03", LATER))
        fine = run(device.telemetry("slot-04", LATER))
        assert missed.faults == ("inoculum_out_of_range",) and fine.faults == ()
        assert run(device.read_od("slot-03", LATER)) is None  # an empty well reads nothing
        read = next(e for e in device.log if e["event"] == "inoculation_read")
        assert read["out_of_range"] == ["slot-03"] and read["od750"]["slot-03"] is None
        assert 0.08 < read["od750"]["slot-04"] < 0.22

    def test_a_deck_that_differs_from_the_setup_sheet_fails_the_whole_build(self, monkeypatch):
        device = PlateScreen(ScreenSettings(seed=8))
        fill(device, slots=device.settings.slot_ids[:8])

        # The operator loaded one rack fewer than the setup sheet says... of zero.
        import algae_sim.lab.screen as screen
        real = screen.Robot

        def short_deck(setup, truth, **kw):
            from dataclasses import replace
            return real(replace(setup, tip_racks=0), truth, **kw)

        monkeypatch.setattr(screen, "Robot", short_deck)
        sample = run(device.telemetry("slot-01", LATER))
        assert sample.faults == ("build_failed",)
        assert sample.dosed_ug == {"nitrate": 0.0, "phosphate": 0.0}
        assert run(device.read_od("slot-01", LATER)) is None
        failed = next(e for e in device.log if e["event"] == "build_failed")
        assert "tips" in failed["error"]


class TestReads:
    def test_growth_follows_the_scarcer_nutrient_and_stays_on_scale(self):
        device = PlateScreen(ScreenSettings(seed=9))
        s = device.settings.slot_ids
        fill(device, slots=s[:4], nitrate=0.0, phosphate=0.0, tag="none")
        fill(device, slots=s[4:8], nitrate=200.0, phosphate=0.0, tag="n-only")
        fill(device, slots=s[8:12], nitrate=200.0, phosphate=10.0, tag="both")

        def mean(slots):
            return statistics.mean(run(device.read_od(x, LATER)).od750 for x in slots)

        none, n_only, both = mean(s[:4]), mean(s[4:8]), mean(s[8:12])
        assert none < n_only < both < 3.5  # under the reader's ceiling: not saturated
        assert both > 3 * none
        reading = run(device.read_od(s[8], LATER))
        # A part plate is built ten minutes after its last command, so it has
        # grown for slightly less than the 72 h since the commands.
        assert not reading.saturated and reading.elapsed_h == pytest.approx(71.83, abs=0.1)

    def test_the_raw_vertical_read_hides_the_edge_effect_a_per_cm_read_shows(self):
        device = PlateScreen(ScreenSettings(layout="fixed", seed=10))
        fill(device, nitrate=100.0, phosphate=5.0)
        truth_of = {}
        raw = {"edge": [], "inner": []}
        per_cm = {"edge": [], "inner": []}
        for slot in device.settings.slot_ids:
            reading = run(device.read_od(slot, LATER))
            truth_of[slot] = device.plates[0].truth
            where = "edge" if is_edge(reading.well) else "inner"
            raw[where].append(reading.od750)
            path_cm = truth_of[slot].path_length_m(reading.well) * 100
            per_cm[where].append(reading.od750 / path_cm)
        # Evaporation concentrates the cells as much as it shortens the column.
        assert statistics.mean(raw["edge"]) == pytest.approx(statistics.mean(raw["inner"]),
                                                             rel=0.01)
        assert statistics.mean(per_cm["edge"]) > 1.10 * statistics.mean(per_cm["inner"])
