"""A nitrate dose-response on a simulated 96-well plate, printed as plate maps.

    uv run python scripts/plate_demo.py

Twelve nitrate levels, one per column, eight replicate wells each (rows A-H).
Every well gets 10 mg P/L medium, the nitrate stock and 20 uL of inoculum, then
the plate sits in the incubator for 4 days. A plate reader reads OD750 at 0, 2
and 4 days.

Two things to look for:
* the dose-response along the columns (more nitrate, more growth, then a plateau);
* rows A and H (edge wells) against the middle rows, for the same nitrate:
  that difference is the edge effect, from evaporation, not from the treatment.

Simulated and illustrative: pipetting error, evaporation and the growth model are
teaching models (docs/model.md, "Microplate").
"""

from __future__ import annotations

import statistics

from algae_sim.plate import COLUMNS, ROWS, Plate, PlateReader, PlateSettings, Stock, is_edge

MEDIUM = Stock("medium", phosphorus_mg_l=10.0)
NITRATE = Stock("nitrate 1 g N/L", nitrogen_mg_l=1000.0)
INOCULUM = Stock("inoculum 1 g/L", biomass_g_l=1.0)
NITRATE_UL = (0, 1, 2, 3, 4, 6, 8, 10, 14, 20, 30, 40)  # per column
SHADES = " .:-=+*#%@"


def build() -> Plate:
    plate = Plate(PlateSettings(seed=11))
    for col, nitrate_ul in zip(COLUMNS, NITRATE_UL, strict=True):
        for row in ROWS:
            well = f"{row}{col}"
            plate.dispense(well, MEDIUM, 180.0 - nitrate_ul)
            if nitrate_ul:
                plate.dispense(well, NITRATE, nitrate_ul)
            plate.dispense(well, INOCULUM, 20.0)
    return plate


def plate_map(reads: dict[str, float | None], title: str, top: float = 3.5) -> None:
    """Same scale on every map (0 to the reader's ceiling), so days compare."""
    print(f"\n{title}  (darker = denser; scale 0-{top:g})")
    print("    " + "".join(f"{c:>3}" for c in COLUMNS))
    for row in ROWS:
        cells = []
        for col in COLUMNS:
            v = reads[f"{row}{col}"] or 0.0
            level = min(len(SHADES) - 1, int(v / top * (len(SHADES) - 1)))
            level = max(level, 1) if v > 0 else 0  # any reading shows, even a faint one
            cells.append(" " + SHADES[level] * 2)
        print(f"  {row} " + "".join(cells))


def main() -> None:
    plate, reader = build(), PlateReader()
    errors = [abs(d.delivered_ul - d.commanded_ul) / d.commanded_ul for d in plate.log]
    print(f"built 96 wells in {len(plate.log)} dispenses; "
          f"median pipetting error {statistics.median(errors):.1%}")
    nitrogen = [round(n / 200 * 1000, 1) for n in NITRATE_UL]
    print("nitrate per column, mg N/L:", nitrogen)
    for day in (0, 2, 4):
        if day:
            plate.advance(48)
        reads = reader.read(plate)
        plate_map(reads, f"day {day} OD750 (vertical read)")
    reads = reader.read(plate)
    print("\nedge effect, day 4, same nitrate (column 6):")
    edge = [reads[f"{r}6"] for r in ROWS if is_edge(f"{r}6")]
    inner = [reads[f"{r}6"] for r in ROWS if not is_edge(f"{r}6")]
    print(f"  rows A/H (edge) mean {statistics.mean(edge):.3f}, "
          f"rows B-G mean {statistics.mean(inner):.3f}")
    a1, d6 = plate.wells["A6"], plate.wells["D6"]
    print(f"  volume left: A6 {a1.volume_ul:.0f} uL, D6 {d6.volume_ul:.0f} uL")


if __name__ == "__main__":
    main()
