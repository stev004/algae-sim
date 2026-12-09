"""The microplate: layout, pipetting truth vs command, evaporation, growth, reader."""

import random
import statistics

import pytest

from algae_sim.plate import (
    WELLS,
    Incubator,
    Pipetting,
    Plate,
    PlateFaults,
    PlateReader,
    PlateSettings,
    Stock,
    is_edge,
    randomised_layout,
)

MEDIUM = Stock("medium", phosphorus_mg_l=10.0)
NITRATE = Stock("nitrate", nitrogen_mg_l=1000.0)
INOCULUM = Stock("inoculum", biomass_g_l=1.0)
EXACT = Pipetting(cv_floor=0.0, cv_small_ul=0.0)  # for tests that need exact volumes


def seeded_well(plate: Plate, well: str, nitrate_ul: float = 10.0) -> None:
    plate.dispense(well, MEDIUM, 180.0 - nitrate_ul)
    if nitrate_ul:
        plate.dispense(well, NITRATE, nitrate_ul)
    plate.dispense(well, INOCULUM, 20.0)


class TestLayout:
    def test_a_plate_has_96_wells_and_36_on_the_edge(self):
        assert len(WELLS) == 96 and len(set(WELLS)) == 96
        assert sum(is_edge(w) for w in WELLS) == 36
        assert is_edge("A5") and is_edge("D12") and not is_edge("D5")

    def test_a_randomised_layout_is_reproducible_per_plate_and_differs_between_plates(self):
        logical = [f"exp{i}" for i in range(30)]
        first = randomised_layout(logical, seed="campaign-1:plate-1")
        assert first == randomised_layout(logical, seed="campaign-1:plate-1")
        assert first != randomised_layout(logical, seed="campaign-1:plate-2")
        assert len(set(first.values())) == 30

    def test_more_conditions_than_wells_is_refused(self):
        with pytest.raises(ValueError):
            randomised_layout([f"x{i}" for i in range(97)], seed="s")


class TestPipetting:
    def test_delivered_volume_scatters_around_the_command_more_at_small_volumes(self):
        rng = random.Random(1)
        pipette = Pipetting()
        big = [pipette.delivered(100.0, rng) for _ in range(2000)]
        small = [pipette.delivered(2.0, rng) for _ in range(2000)]
        assert statistics.mean(big) == pytest.approx(100.0, rel=0.01)
        assert statistics.stdev(small) / 2.0 > statistics.stdev(big) / 100.0

    def test_the_log_keeps_both_what_was_commanded_and_what_arrived(self):
        plate = Plate()
        delivered = plate.dispense("B3", MEDIUM, 50.0)
        entry = plate.log[-1]
        assert (entry.well, entry.commanded_ul, entry.delivered_ul) == ("B3", 50.0, delivered)
        assert plate.wells["B3"].volume_ul == delivered  # only the truth changes the well

    def test_a_missed_aspiration_delivers_nothing(self):
        plate = Plate(PlateSettings(faults=PlateFaults(missed_aspiration=frozenset({"C4"}))))
        assert plate.dispense("C4", INOCULUM, 20.0) == 0.0
        assert plate.wells["C4"].biomass_mg == 0.0

    def test_overfilling_a_well_is_refused_before_anything_moves(self):
        plate = Plate()
        plate.dispense("A1", MEDIUM, 300.0)
        with pytest.raises(ValueError, match="more than"):
            plate.dispense("A1", MEDIUM, 100.0)


    def test_a_pipetting_error_that_overfills_spills_and_is_logged(self):
        heavy = Pipetting(cv_floor=0.0, cv_small_ul=0.0, bias=0.10)  # delivers 10 % extra
        plate = Plate(PlateSettings(pipetting=heavy))
        plate.dispense("A2", NITRATE, 350.0)  # commanded fits in 360; 385 arrives
        entry = plate.log[-1]
        assert plate.wells["A2"].volume_ul == 360.0
        assert entry.spilled_ul == pytest.approx(25.0)
        conc = plate.wells["A2"].mg_per_l(plate.wells["A2"].nitrogen_mg)
        assert conc == pytest.approx(1000.0)  # the spill took its share; the mix is unchanged


class TestEvaporation:
    def test_edge_wells_lose_water_faster_and_keep_their_cells(self):
        plate = Plate(PlateSettings(pipetting=EXACT))
        for well in ("A1", "D5"):
            seeded_well(plate, well)
        cells = plate.wells["A1"].biomass_mg
        plate.advance(48)
        assert plate.wells["A1"].volume_ul < plate.wells["D5"].volume_ul < 200.0
        assert plate.path_length_m("A1") < plate.path_length_m("D5")
        assert plate.wells["A1"].biomass_mg > cells  # still growing, nothing evaporated away

    def test_evaporation_concentrates_what_is_left(self):
        plate = Plate(PlateSettings(pipetting=EXACT))
        plate.dispense("A1", NITRATE, 100.0)  # no cells: nothing takes the nitrate up
        before = plate.wells["A1"].mg_per_l(plate.wells["A1"].nitrogen_mg)
        plate.advance(72)
        after = plate.wells["A1"].mg_per_l(plate.wells["A1"].nitrogen_mg)
        assert after > before


class TestGrowth:
    def test_more_nitrate_grows_more_and_no_inoculum_grows_nothing(self):
        plate = Plate(PlateSettings(pipetting=EXACT))
        seeded_well(plate, "B2", nitrate_ul=0.0)
        seeded_well(plate, "B3", nitrate_ul=40.0)
        plate.dispense("B4", MEDIUM, 200.0)
        plate.advance(96)
        assert plate.wells["B3"].biomass_g_l > plate.wells["B2"].biomass_g_l
        assert plate.wells["B4"].biomass_mg == 0.0

    def test_a_cold_incubator_grows_less(self):
        warm, cold = Plate(PlateSettings(pipetting=EXACT)), Plate(
            PlateSettings(pipetting=EXACT), Incubator(temperature_c=12.0))
        for plate in (warm, cold):
            seeded_well(plate, "C3")
            plate.advance(72)
        assert cold.wells["C3"].biomass_g_l < warm.wells["C3"].biomass_g_l

    def test_a_contaminated_well_crashes(self):
        faults = PlateFaults(contaminated=frozenset({"D4"}))
        plate = Plate(PlateSettings(pipetting=EXACT, faults=faults))
        for well in ("D4", "D5"):
            seeded_well(plate, well)
        plate.advance(96)
        assert plate.wells["D4"].biomass_g_l < 0.5 * plate.wells["D5"].biomass_g_l


class TestTime:
    def test_many_short_advances_make_the_same_plate_as_one_long_one(self):
        def plate_after(advances):
            plate = Plate(PlateSettings(pipetting=EXACT))
            seeded_well(plate, "C5")
            for hours in advances:
                plate.advance(hours)
            return plate
        one = plate_after([24.0])
        many = plate_after([1 / 60] * (24 * 60))  # one minute at a time, 5-minute steps
        assert many.elapsed_h == pytest.approx(one.elapsed_h)
        assert many.wells["C5"].biomass_mg == pytest.approx(one.wells["C5"].biomass_mg)


class TestReader:
    def test_absorbance_scales_with_path_and_concentration_plus_blank(self):
        plate = Plate(PlateSettings(pipetting=EXACT))
        seeded_well(plate, "E5")
        reader = PlateReader(noise_sd=0.0)
        reading = reader.read(plate, ["E5"])["E5"]
        state = plate.wells["E5"]
        expected = 0.04 + 3.2 * state.biomass_g_l * plate.path_length_m("E5") * 100
        assert reading == pytest.approx(expected, abs=1e-4)
        assert plate.path_length_m("E5") * 100 == pytest.approx(0.62, abs=0.01)  # not 1 cm

    def test_empty_wells_have_no_reading_and_dense_ones_saturate(self):
        plate = Plate(PlateSettings(pipetting=EXACT))
        plate.dispense("F6", Stock("thick", biomass_g_l=20.0), 200.0)
        reads = PlateReader().read(plate, ["F6", "F7"])
        assert reads["F7"] is None and reads["F6"] == 3.5

    def test_same_seeds_give_the_same_plate(self):
        def run():
            plate = Plate(PlateSettings(seed=3))
            for well in WELLS[:12]:
                seeded_well(plate, well)
            plate.advance(24)
            return PlateReader().read(plate, list(WELLS[:12]))
        assert run() == run()
