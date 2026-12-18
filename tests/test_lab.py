"""The simulated liquid handler (optional ``lab`` extra): planning, preflight, two sets
of books, the plate-reader backend, and PyLabRobot's own errors mid-run."""

import asyncio

import pytest

pytest.importorskip("pylabrobot")

from pylabrobot.resources.errors import NoTipError, TooLittleLiquidError

from algae_sim.lab import (
    DeckSetup,
    PreflightError,
    Recipe,
    Robot,
    Source,
    compile_protocol,
    preflight,
)
from algae_sim.plate import (
    COLUMNS,
    ROWS,
    Pipetting,
    Plate,
    PlateFaults,
    PlateSettings,
    Stock,
)

MEDIUM = Stock("medium", phosphorus_mg_l=10.0)
NITRATE = Stock("nitrate", nitrogen_mg_l=1000.0)
INOCULUM = Stock("inoculum", biomass_g_l=1.0)
ORDER = ("medium", "nitrate", "inoculum")
EXACT = Pipetting(cv_floor=0.0, cv_small_ul=0.0)


def setup(*, tip_racks: int = 2, medium_ul: float = 30_000, nitrate_ul: float = 8_000,
          inoculum_ul: float = 8_000) -> DeckSetup:
    return DeckSetup(sources=(Source(MEDIUM, medium_ul), Source(NITRATE, nitrate_ul),
                              Source(INOCULUM, inoculum_ul)), tip_racks=tip_racks)


def recipe(well: str, nitrate_ul: float = 10.0, inoculum_ul: float = 20.0) -> Recipe:
    return Recipe(well, {"medium": 200.0 - nitrate_ul - inoculum_ul,
                         "nitrate": nitrate_ul, "inoculum": inoculum_ul})


def full_plate() -> list[Recipe]:
    """Nitrate rising across the columns, 0 in column 1."""
    return [recipe(f"{row}{col}", nitrate_ul=2.0 * (col - 1)) for col in COLUMNS for row in ROWS]


def run(coro):
    return asyncio.run(coro)


async def started(deck: DeckSetup, truth: Plate) -> Robot:
    robot = Robot(deck, truth)
    await robot.start()
    return robot


class TestCompile:
    def test_one_stock_at_a_time_in_mixing_order_column_by_column(self):
        protocol = compile_protocol(full_plate(), ORDER)
        stocks = [s.stock for s in protocol.steps]
        assert stocks == sorted(stocks, key=ORDER.index)  # medium, then nitrate, then cells
        nitrate_columns = [s.column for s in protocol.steps if s.stock == "nitrate"]
        assert nitrate_columns == list(range(2, 13))  # column 1 has none: no movement
        first = protocol.steps[0]
        assert first.channels == tuple(range(8))
        assert first.wells == tuple(f"{r}1" for r in ROWS)

    def test_tips_are_reused_for_medium_but_fresh_for_every_inoculum_column(self):
        protocol = compile_protocol(full_plate(), ORDER)
        medium = [s for s in protocol.steps if s.stock == "medium"]
        cells = [s for s in protocol.steps if s.stock == "inoculum"]
        assert medium[0].pick_up == tuple(range(8))
        assert all(not s.pick_up for s in medium[1:])
        assert [s.discard_after for s in medium] == [False] * 11 + [True]
        assert all(s.pick_up == tuple(range(8)) and s.discard_after and s.mix for s in cells)
        assert protocol.tips_needed == 8 + 8 + 12 * 8

    def test_wells_that_get_none_of_a_stock_leave_their_channel_idle(self):
        protocol = compile_protocol([recipe("A1", 0.0), recipe("C1", 5.0)], ORDER)
        (nitrate,) = [s for s in protocol.steps if s.stock == "nitrate"]
        assert nitrate.wells == ("C1",) and nitrate.channels == (2,)

    def test_bad_recipes_are_refused(self):
        with pytest.raises(ValueError, match="no well"):
            compile_protocol([recipe("I1")], ORDER)
        with pytest.raises(ValueError, match="two recipes"):
            compile_protocol([recipe("A1"), recipe("A1")], ORDER)
        with pytest.raises(ValueError, match="aren't in the order"):
            compile_protocol([Recipe("A1", {"glucose": 5.0})], ORDER)


class TestPreflight:
    def test_a_full_plate_fits_the_standard_deck(self):
        preflight(compile_protocol(full_plate(), ORDER), setup())

    def test_too_few_tips_is_refused(self):
        with pytest.raises(PreflightError, match="tips: the protocol uses 112, the deck has 96"):
            preflight(compile_protocol(full_plate(), ORDER), setup(tip_racks=1))

    def test_dead_volume_counts_even_when_the_trough_holds_enough_liquid(self):
        protocol = compile_protocol(full_plate(), ORDER)
        assert protocol.volume_needed_ul("inoculum") == 1920.0
        # 3 mL is more than the 1.92 mL drawn, but not with 5 mL the tip can't reach.
        with pytest.raises(PreflightError, match=r"inoculum: needs 1,920 uL plus 5,000"):
            preflight(protocol, setup(inoculum_ul=3_000))

    def test_every_problem_is_reported_at_once(self):
        recipes = [recipe("A1", nitrate_ul=0.5), Recipe("B1", {"medium": 320.0, "inoculum": 50.0})]
        with pytest.raises(PreflightError) as caught:
            preflight(compile_protocol(recipes, ORDER), setup(tip_racks=0))
        problems = "\n".join(caught.value.problems)
        assert "tips" in problems
        assert "A1: 0.5 uL of nitrate is below the 1 uL minimum" in problems
        assert "B1: 320 uL of medium is more than one 300 uL tip holds" in problems
        assert "B1: 370 uL would overflow a 360 uL well" in problems

    def test_a_stock_missing_from_the_deck_is_refused(self):
        deck = DeckSetup(sources=(Source(MEDIUM, 30_000), Source(INOCULUM, 8_000)))
        with pytest.raises(PreflightError, match="nitrate: not on the deck"):
            preflight(compile_protocol([recipe("A1")], ORDER), deck)

    def test_a_failed_preflight_moves_nothing(self):
        truth = Plate(PlateSettings(seed=1))
        robot = run(started(setup(inoculum_ul=3_000), truth))
        with pytest.raises(PreflightError):
            run(robot.run(compile_protocol(full_plate(), ORDER)))
        assert robot.tips_used == 0 and not robot.records
        assert robot.trough_ul("medium") == 30_000
        assert not truth.log and all(w.volume_ul == 0 for w in truth.wells.values())

    def test_a_used_plate_is_refused(self):
        truth = Plate(PlateSettings(seed=1))
        robot = run(started(setup(), truth))
        protocol = compile_protocol([recipe("A1"), recipe("B2")], ORDER)
        run(robot.run(protocol))
        with pytest.raises(PreflightError, match="plate already used: A1, B2"):
            run(robot.run(protocol))


class TestTwoSetsOfBooks:
    def test_the_robot_books_commanded_volumes_and_the_plate_holds_delivered_ones(self):
        truth = Plate(PlateSettings(seed=5))
        robot = run(started(setup(), truth))
        run(robot.run(compile_protocol(full_plate(), ORDER)))
        # PyLabRobot's books: exactly what was commanded, in wells and troughs.
        assert all(robot.commanded_ul(f"{r}{c}") == pytest.approx(200.0)
                   for r in ROWS for c in COLUMNS)
        assert robot.trough_ul("inoculum") == pytest.approx(8_000 - 96 * 20.0)
        # The truth: every dispense logged with both numbers, and they differ.
        assert len(truth.log) == 96 * 3 - 8  # column 1 got no nitrate
        assert all(d.commanded_ul > 0 for d in truth.log)
        assert any(d.delivered_ul != d.commanded_ul for d in truth.log)
        delivered = [w.volume_ul for w in truth.wells.values()]
        assert all(150 < v < 250 for v in delivered)
        assert any(v != pytest.approx(200.0, abs=1e-9) for v in delivered)

    def test_dispenses_carry_the_stocks_into_the_truth(self):
        truth = Plate(PlateSettings(seed=5, pipetting=EXACT))
        robot = run(started(setup(), truth))
        run(robot.run(compile_protocol([recipe("D4", nitrate_ul=10.0)], ORDER)))
        well = truth.wells["D4"]
        assert well.volume_ul == pytest.approx(200.0)
        assert well.mg_per_l(well.nitrogen_mg) == pytest.approx(50.0)  # 10 uL of 1 g/L in 200
        assert well.biomass_g_l == pytest.approx(0.1)
        assert well.inoculated_h == 0.0
        assert [d.stock for d in truth.log] == ["medium", "nitrate", "inoculum"]

    def test_a_missed_aspiration_shows_in_the_truth_but_not_the_robots_books(self):
        faults = PlateFaults(missed_aspiration=frozenset({"A1"}))
        truth = Plate(PlateSettings(seed=5, pipetting=EXACT, faults=faults))
        robot = run(started(setup(), truth))
        run(robot.run(compile_protocol([recipe("A1"), recipe("B1")], ORDER)))
        assert robot.commanded_ul("A1") == robot.commanded_ul("B1") == pytest.approx(200.0)
        assert truth.wells["A1"].volume_ul == 0.0
        assert truth.wells["B1"].volume_ul == pytest.approx(200.0)


    def test_hidden_over_delivery_spills_instead_of_aborting_a_safe_run(self):
        # 300 + 60 uL fills a 360 uL well exactly on the robot's books. A +10 %
        # bias over-delivers the first dispense, which only the truth knows about.
        biased = Pipetting(cv_floor=0.0, cv_small_ul=0.0, bias=0.10)
        truth = Plate(PlateSettings(seed=5, pipetting=biased))
        robot = run(started(setup(), truth))
        full = Recipe("A1", {"medium": 300.0, "inoculum": 60.0})
        run(robot.run(compile_protocol([full], ("medium", "inoculum"))))
        assert robot.commanded_ul("A1") == pytest.approx(360.0)
        assert truth.wells["A1"].volume_ul == pytest.approx(360.0)  # capped by the spill
        assert [d.stock for d in truth.log] == ["medium", "inoculum"]  # both delivered
        assert truth.log[-1].spilled_ul == pytest.approx(330.0 + 66.0 - 360.0)


class TestReaderBackend:
    def test_it_reads_plausible_od750_through_pylabrobot(self):
        truth = Plate(PlateSettings(seed=2))
        robot = run(started(setup(), truth))
        recipes = [recipe("A1", nitrate_ul=0.0), recipe("B6", nitrate_ul=20.0),
                   Recipe("C6", {"medium": 200.0})]  # no cells: a blank
        run(robot.run(compile_protocol(recipes, ORDER)))
        run(robot.move_plate_to_reader())
        day0 = run(robot.read_od())
        assert len(day0) == 96 and day0["H12"] is None  # empty wells read nothing
        assert day0["C6"] == pytest.approx(0.04, abs=0.015)  # the blank
        # 0.1 g/L through a ~0.62 cm column at 3.2 OD per g/L per cm, plus the blank.
        assert day0["B6"] == pytest.approx(0.04 + 3.2 * 0.1 * 0.62, abs=0.03)
        truth.advance(72)
        day3 = run(robot.read_od())
        assert day3["B6"] > day3["A1"] > day0["A1"]  # nitrate-fed grows past nitrate-free
        assert day3["C6"] == pytest.approx(0.04, abs=0.015)

    def test_only_od750_is_modelled(self):
        robot = run(started(setup(), Plate()))
        run(robot.move_plate_to_reader())
        with pytest.raises(ValueError, match="OD750 only"):
            run(robot.lab.reader.read_absorbance(wavelength=600, use_new_return_type=True))


class TestRunTimeErrors:
    def test_a_rack_emptier_than_the_setup_sheet_stops_the_run_with_no_tip_error(self):
        truth = Plate(PlateSettings(seed=4))
        robot = run(started(setup(), truth))
        # The operator loaded a half-used second rack; the setup sheet says it's full.
        for spot in robot.lab.tip_racks[1].get_all_items()[:48]:
            spot.empty()
        protocol = compile_protocol(full_plate(), ORDER)
        with pytest.raises(NoTipError) as caught:
            run(robot.run(protocol))  # preflight passes: 112 tips <= 192 declared
        assert "stopped at step" in "".join(caught.value.__notes__)
        # Rack 1 covered medium, nitrate and 10 inoculum columns; the 11th fails.
        built = [w for w, s in truth.wells.items() if s.biomass_mg > 0]
        assert len(built) == 80
        assert truth.wells["A11"].biomass_mg == 0 and truth.wells["A11"].volume_ul > 0

    def test_a_trough_lower_than_declared_stops_the_run_with_too_little_liquid(self):
        truth = Plate(PlateSettings(seed=4))
        robot = run(started(setup(), truth))
        robot.lab.troughs["inoculum"].tracker.set_volume(500.0)  # spilt, say
        with pytest.raises(TooLittleLiquidError):
            run(robot.run(compile_protocol(full_plate(), ORDER)))
        assert sum(s.biomass_mg > 0 for s in truth.wells.values()) == 24  # 3 columns
