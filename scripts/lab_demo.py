"""A nitrate x phosphate dose-response plate, built by a simulated robot.

    uv sync --extra lab
    uv run python scripts/lab_demo.py            # quiet
    uv run python scripts/lab_demo.py --chatter  # also print PyLabRobot's simulator log

A Hamilton STARlet (PyLabRobot's simulator) builds a 96-well grid: 12 nitrate
levels across the columns, 8 phosphate levels down the rows. Every well gets base
medium (no N, no P), the two nutrient stocks, then 20 uL of inoculum, mixed in.
The robot checks its tips and troughs before it moves, books the volumes it was
told to pipette, and the hidden plate receives what the pipette really delivered.
The plate then moves to the plate reader, which PyLabRobot drives through
algae-sim's backend, and is read at 0, 2 and 4 days.

What to look for:
* the preflight summary: tips and stock needed against what's loaded;
* commanded vs delivered: the robot's books and the truth disagree, most at 1-2 uL;
* the day-4 map: growth rises to the right (nitrate) until phosphate runs out,
  and down (phosphate) until nitrate does: whichever is scarcer sets the ceiling.
  "sat" marks wells past the reader's 3.5 ceiling; a real screen would dilute
  them or read a shorter path.

Simulated and illustrative: pipetting error, dead volumes, evaporation and the
growth model are teaching models (docs/model.md, "Microplate"). The nutrient
model is not validated (docs/validation-nutrients.md).
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import statistics

from algae_sim.lab import DeckSetup, Recipe, Robot, Source, compile_protocol
from algae_sim.plate import COLUMNS, ROWS, Plate, PlateSettings, Stock

MEDIUM = Stock("medium")  # base medium: no nitrogen, no phosphorus
NITRATE = Stock("nitrate", nitrogen_mg_l=1000.0)  # 1 g N/L
PHOSPHATE = Stock("phosphate", phosphorus_mg_l=100.0)  # 100 mg P/L
INOCULUM = Stock("inoculum", biomass_g_l=1.0)
ORDER = ("medium", "nitrate", "phosphate", "inoculum")

NITRATE_UL = (0, 1, 2, 3, 4, 6, 8, 10, 14, 20, 30, 40)  # per column 1-12
PHOSPHATE_UL = (0, 1, 2, 3, 4, 6, 10, 20)  # per row A-H
INOCULUM_UL = 20.0
WELL_UL = 200.0

SETUP = DeckSetup(
    sources=(
        Source(MEDIUM, volume_ul=40_000),
        Source(NITRATE, volume_ul=8_000),
        Source(PHOSPHATE, volume_ul=8_000),
        Source(INOCULUM, volume_ul=10_000),
    ),
    tip_racks=2,
)


def recipes() -> list[Recipe]:
    out = []
    for col, n_ul in zip(COLUMNS, NITRATE_UL, strict=True):
        for row, p_ul in zip(ROWS, PHOSPHATE_UL, strict=True):
            out.append(Recipe(f"{row}{col}", {
                "medium": WELL_UL - INOCULUM_UL - n_ul - p_ul,
                "nitrate": n_ul,
                "phosphate": p_ul,
                "inoculum": INOCULUM_UL,
            }))
    return out


def cell(value: float | None, ceiling: float) -> str:
    if value is None:
        return f"{'-':>6}"
    return f"{'sat':>6}" if value >= ceiling else f"{value:>6.2f}"


def print_map(reads: dict[str, float | None], title: str, ceiling: float) -> None:
    """Numeric plate map: columns are nitrate (mg N/L), rows phosphate (mg P/L)."""
    n_mg = [n * NITRATE.nitrogen_mg_l / WELL_UL for n in NITRATE_UL]
    p_mg = [p * PHOSPHATE.phosphorus_mg_l / WELL_UL for p in PHOSPHATE_UL]
    print(f"\n{title}")
    print("  mg P/L \\ mg N/L " + "".join(f"{n:>6.0f}" for n in n_mg))
    for row, p in zip(ROWS, p_mg, strict=True):
        cells = "".join(cell(reads[f"{row}{c}"], ceiling) for c in COLUMNS)
        print(f"  {row}  {p:>5.1f}        " + cells)


async def run(chatter: bool) -> None:
    truth = Plate(PlateSettings(seed=3))
    robot = Robot(SETUP, truth)
    protocol = compile_protocol(recipes(), ORDER)

    print(f"protocol: {len(protocol.steps)} head movements, {protocol.tips_needed} tips "
          f"(deck has {SETUP.tips_loaded})")
    for source in SETUP.sources:
        need = protocol.volume_needed_ul(source.name)
        print(f"  {source.name:<10} needs {need:>7,.0f} uL + {source.dead_volume_ul:,.0f} dead, "
              f"loaded {source.volume_ul:>6,.0f} uL")

    log = io.StringIO()
    quiet = contextlib.nullcontext() if chatter else contextlib.redirect_stdout(log)
    with quiet:
        await robot.start()
        await robot.run(protocol)  # preflight runs first, inside run()
        await robot.move_plate_to_reader()
    print(f"built 96 wells; {robot.tips_used} tips used; "
          f"PyLabRobot simulator printed {log.getvalue().count(chr(10))} lines (--chatter to see)")

    errors = [(d.delivered_ul - d.commanded_ul) / d.commanded_ul for d in truth.log]
    small = [e for d, e in zip(truth.log, errors, strict=True) if d.commanded_ul <= 2]
    print(f"commanded vs delivered over {len(truth.log)} dispenses: median |error| "
          f"{statistics.median(abs(e) for e in errors):.1%}, at 1-2 uL "
          f"{statistics.median(abs(e) for e in small):.1%}")
    well = "H12"
    print(f"  {well}: robot's books {robot.commanded_ul(well):.1f} uL, "
          f"truth {truth.wells[well].volume_ul:.1f} uL")

    for day in (0, 2, 4):
        if day:
            truth.advance(48)
        reads = await robot.read_od()
        values = [v for v in reads.values() if v is not None]
        print(f"day {day}: OD750 {min(values):.2f} to {max(values):.2f}")
    ceiling = robot.lab.reader.backend.model.max_absorbance
    print_map(reads, "day 4 OD750 (vertical read, raw absorbance)", ceiling)
    with quiet:
        await robot.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--chatter", action="store_true",
                        help="print PyLabRobot's simulator log of every robot movement")
    asyncio.run(run(parser.parse_args().chatter))


if __name__ == "__main__":
    main()
