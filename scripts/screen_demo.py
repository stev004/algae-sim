"""AutoLab drives a 96-well nutrient screen, then a check of what the layout does.

    uv sync --all-extras
    uv run python scripts/screen_demo.py

Part 1 runs the campaign in ``configs/plate-screen.yaml``: three plates, 24 recipes
a plate, 4 replicate wells a recipe. AutoLab proposes the nitrate and phosphate
levels, a simulated STARlet builds each plate in one pass, a plate reader reads
OD750 at 24, 48 and 72 h, and AutoLab's QC decides which wells count. Three
faults are injected (see the config) to show the replicate rule working.

Part 2 asks whether the randomised layout matters in this model. It builds one
plate where every well gets the *same* recipe, so any difference between the 24
"recipes" is a plate effect, and compares the two layouts on two read-outs:

* the raw vertical read AutoLab uses, and
* that read divided by the liquid height (the "pathlength correction" many
  readers offer, which reports OD per cm).

Simulated and illustrative throughout; the nutrient model failed its validation
check (docs/validation-nutrients.md). Nothing here is a prediction.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
from datetime import UTC, datetime, timedelta
from pathlib import Path

from algae_sim.autolab.plate_campaign import report, run_screen
from algae_sim.lab.screen import PlateScreen, ScreenSettings
from algae_sim.plate import is_edge

START = datetime(2026, 1, 1, tzinfo=UTC)
GROUP = 4  # replicate wells per recipe, as in the campaign
HOURS = 72


async def uniform_plates(layout: str, plates: int = 2, nitrate: float = 100.0,
                         phosphate: float = 5.0) -> list[list[tuple[float, float, int]]]:
    """Build ``plates`` plates with one recipe in every slot, one after another.

    Returns, per plate, each group's mean raw read, mean per-cm read and how many
    of its wells sit on the edge.
    """
    device = PlateScreen(ScreenSettings(layout=layout, seed=11))
    slots = device.settings.slot_ids
    out = []
    start = START
    for number in range(plates):
        for i, slot in enumerate(slots):
            ack = device.queue(slot, f"uniform-{number}-{i}",
                               {"nitrate": nitrate, "phosphate": phosphate}, start)
            assert ack.accepted, ack.rejection_message
        at = start + timedelta(hours=HOURS)
        groups = []
        for g in range(len(slots) // GROUP):
            raw, per_cm, edges = [], [], 0
            for slot in slots[g * GROUP:(g + 1) * GROUP]:
                reading = await device.read_od(slot, at)
                # The liquid height stands in for a reader's water-peak path estimate.
                path_cm = device.plates[number].truth.path_length_m(reading.well) * 100
                raw.append(reading.od750)
                per_cm.append(reading.od750 / path_cm)
                edges += is_edge(reading.well)
            groups.append((statistics.mean(raw), statistics.mean(per_cm), edges))
        for slot in slots:
            await device.finish(slot, "layout check done", at)
        out.append(groups)
        start = at
    return out


def spread(values: list[float]) -> float:
    """Highest group mean over lowest, as a percentage gap."""
    return (max(values) / min(values) - 1) * 100


def layout_check() -> str:
    lines = [f"One recipe in all 96 wells, read at {HOURS} h, on two plates; 24 groups of "
             f"{GROUP} wells stand in for 24 recipes."]
    for layout in ("fixed", "randomised"):
        first, second = asyncio.run(uniform_plates(layout))
        all_edge = sum(1 for _, _, edges in first if edges == GROUP)
        lines.append(f"  {layout}: {all_edge} groups sit entirely on the edge of plate 1")
        for label, column in (("raw read (what AutoLab uses)", 0), ("per-cm read", 1)):
            a, b = [g[column] for g in first], [g[column] for g in second]
            lines.append(
                f"    {label:<28} highest group {spread(a):4.1f} % above lowest; "
                f"same groups high on both plates: r = {statistics.correlation(a, b):+.2f}"
            )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path, default=Path("runs/plate-screen"))
    parser.add_argument("--skip-campaign", action="store_true", help="only the layout check")
    args = parser.parse_args()
    import optuna

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    if not args.skip_campaign:
        print("== AutoLab drives the screen ==")
        print(report(run_screen(args.output_dir)))
        print()
    print("== Does the layout matter here? ==")
    print(layout_check())


if __name__ == "__main__":
    main()
