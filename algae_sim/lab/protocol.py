"""Recipes in, pipetting steps out, and the checks a robot runs before anything moves.

This module is plain Python (no PyLabRobot), so the planning logic reads on its own:

* ``compile_protocol`` turns a list of well recipes ("A1 gets 150 uL medium, 10 uL
  nitrate, ...") into the steps an 8-channel head performs: one plate column per
  step, channel *i* serving row *i*, one stock at a time.
* ``preflight`` compares the compiled protocol with the deck setup sheet (what the
  operator says is loaded) and refuses to start if anything would run out, listing
  every problem at once. A robot that fails at well 70 of 96 has wasted a plate
  and the stocks in it; a check up front costs nothing.

Two lab rules are built in, and both are why the steps look the way they do:

* **Mixing order.** Stocks go in the order given; the screen uses medium first,
  then nutrients, then the inoculum last, so cells land in finished medium rather
  than in a concentrated nitrate or phosphate drop.
* **Tip use.** Stocks dispensed into wells that hold no cells yet are dispensed from
  above without touching the liquid, so one set of tips can serve every column
  of that stock. A stock in ``fresh_tips_for`` (the inoculum, by default) touches
  the culture and is mixed in, so it gets fresh tips for every column.

Volumes and dead volumes here are the *commanded* ones: what the robot believes.
What the pipette actually delivers is decided later, by ``algae_sim.plate.Plate``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from algae_sim.plate import COLUMNS, ROWS, WELLS, Stock

# One trough carrier on the deck holds four troughs (Hamilton Trough_CAR_4R200_A00).
MAX_SOURCES = 4
# One tip carrier holds five racks (Hamilton TIP_CAR_480_A00).
MAX_TIP_RACKS = 5


@dataclass(frozen=True, slots=True)
class Source:
    """One trough of stock on the deck, as the setup sheet declares it.

    ``dead_volume_ul`` is what a pipette can't reach: the tip has to stay below
    the surface, so the last few mL in a V-bottom trough are unusable. 5 mL for
    a 200 mL trough is illustrative, not a Hamilton figure; PyLabRobot's own
    volume tracker has no dead volume and would let a protocol drain a trough
    to zero, which no real one can.
    """

    stock: Stock
    volume_ul: float
    dead_volume_ul: float = 5_000.0

    def __post_init__(self) -> None:
        if self.volume_ul < 0 or self.dead_volume_ul < 0:
            raise ValueError("volumes can't be negative")

    @property
    def name(self) -> str:
        return self.stock.name


@dataclass(frozen=True, slots=True)
class DeckSetup:
    """The setup sheet: what the operator loaded, and the hardware's limits.

    Limits are for Hamilton 300 uL standard tips and a Corning 360 uL flat-bottom
    96-well plate. ``min_volume_ul`` is the smallest volume the method allows
    (illustrative): below about 1 uL an air-displacement pipette's error grows
    fast, and real methods switch to smaller tips or a pre-dilution instead.
    ``tip_max_volume_ul`` is the tip's rated 300 uL; PyLabRobot's tip object says
    400 uL, its physical capacity including the air gap, which a method shouldn't
    fill with liquid.
    """

    sources: tuple[Source, ...]
    tip_racks: int = 2
    tips_per_rack: int = 96
    tip_max_volume_ul: float = 300.0
    well_max_volume_ul: float = 360.0
    min_volume_ul: float = 1.0

    def __post_init__(self) -> None:
        names = [s.name for s in self.sources]
        if len(set(names)) != len(names):
            raise ValueError("stock names on the deck must be unique")
        if not 1 <= len(self.sources) <= MAX_SOURCES:
            raise ValueError(f"the trough carrier holds 1 to {MAX_SOURCES} troughs")
        if not 0 <= self.tip_racks <= MAX_TIP_RACKS:
            raise ValueError(f"the tip carrier holds 0 to {MAX_TIP_RACKS} racks")

    @property
    def tips_loaded(self) -> int:
        return self.tip_racks * self.tips_per_rack

    def source(self, name: str) -> Source:
        for s in self.sources:
            if s.name == name:
                return s
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class Recipe:
    """What one well should receive, in uL per stock name. Zero means none."""

    well: str
    volumes_ul: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class Step:
    """One movement of the 8-channel head: one stock into (part of) one column.

    ``channels[i]`` serves ``wells[i]`` with ``volumes_ul[i]``. ``pick_up`` names
    the channels that take fresh tips before this step (empty: keep the tips
    already on). ``discard_after`` drops every mounted tip into the waste.
    """

    stock: str
    column: int
    wells: tuple[str, ...]
    channels: tuple[int, ...]
    volumes_ul: tuple[float, ...]
    pick_up: tuple[int, ...]
    discard_after: bool
    mix: bool


@dataclass(frozen=True, slots=True)
class Protocol:
    recipes: tuple[Recipe, ...]
    steps: tuple[Step, ...]

    @property
    def tips_needed(self) -> int:
        return sum(len(step.pick_up) for step in self.steps)

    def volume_needed_ul(self, stock: str) -> float:
        return sum(sum(s.volumes_ul) for s in self.steps if s.stock == stock)

    @property
    def stocks(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(step.stock for step in self.steps))


class PreflightError(ValueError):
    """The protocol can't run on this deck. ``problems`` lists every reason."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = list(problems)
        super().__init__("preflight failed, nothing moved:\n  - " + "\n  - ".join(problems))


def compile_protocol(
    recipes: Iterable[Recipe],
    order: Sequence[str],
    *,
    fresh_tips_for: Iterable[str] = ("inoculum",),
    mix_after: Iterable[str] = ("inoculum",),
) -> Protocol:
    """Turn well recipes into head movements, stock by stock in ``order``.

    Within a stock the head works column by column (1 to 12), so each step is one
    aspirate from the trough and one dispense into up to 8 wells. Wells that get
    none of a stock are skipped by leaving their channel idle, not by a zero-volume
    dispense, which a real robot would still travel for.
    """
    recipes = tuple(recipes)
    fresh = set(fresh_tips_for)
    mixed = set(mix_after)
    by_well: dict[str, Recipe] = {}
    for recipe in recipes:
        if recipe.well not in WELLS:
            raise ValueError(f"no well {recipe.well!r} on a 96-well plate")
        if recipe.well in by_well:
            raise ValueError(f"well {recipe.well} has two recipes")
        unknown = set(recipe.volumes_ul) - set(order)
        if unknown:
            raise ValueError(f"{recipe.well}: stocks {sorted(unknown)} aren't in the order")
        if any(v < 0 for v in recipe.volumes_ul.values()):
            raise ValueError(f"{recipe.well}: volumes can't be negative")
        by_well[recipe.well] = recipe

    steps: list[Step] = []
    for stock in order:
        columns: list[tuple[int, list[tuple[int, str, float]]]] = []
        for col in COLUMNS:
            entries = []
            for channel, row in enumerate(ROWS):
                well = f"{row}{col}"
                volume = by_well[well].volumes_ul.get(stock, 0.0) if well in by_well else 0.0
                if volume > 0:
                    entries.append((channel, well, float(volume)))
            if entries:
                columns.append((col, entries))
        if not columns:
            continue
        # Reused tips: pick up once, for every channel this stock will ever use.
        all_channels = tuple(sorted({ch for _, entries in columns for ch, _, _ in entries}))
        for i, (col, entries) in enumerate(columns):
            channels = tuple(ch for ch, _, _ in entries)
            if stock in fresh:
                pick_up, discard = channels, True
            else:
                pick_up = all_channels if i == 0 else ()
                discard = i == len(columns) - 1
            steps.append(Step(
                stock=stock,
                column=col,
                wells=tuple(w for _, w, _ in entries),
                channels=channels,
                volumes_ul=tuple(v for _, _, v in entries),
                pick_up=pick_up,
                discard_after=discard,
                mix=stock in mixed,
            ))
    return Protocol(recipes=recipes, steps=tuple(steps))


def preflight(protocol: Protocol, setup: DeckSetup) -> None:
    """Refuse to start unless the setup sheet covers the whole protocol.

    Checks, all before any movement: every stock is on the deck; enough tips; each
    trough holds what the protocol draws *plus* its dead volume; every single
    pipetting volume is within the tip's range; no well would overflow. Every
    failure is collected, so the operator fixes the deck once, not once per error.
    """
    problems: list[str] = []
    names = {s.name for s in setup.sources}
    for stock in protocol.stocks:
        if stock not in names:
            problems.append(f"{stock}: not on the deck")

    if protocol.tips_needed > setup.tips_loaded:
        problems.append(
            f"tips: the protocol uses {protocol.tips_needed}, the deck has "
            f"{setup.tips_loaded} ({setup.tip_racks} racks of {setup.tips_per_rack})"
        )

    for source in setup.sources:
        needed = protocol.volume_needed_ul(source.name)
        if needed and needed + source.dead_volume_ul > source.volume_ul:
            short = needed + source.dead_volume_ul - source.volume_ul
            problems.append(
                f"{source.name}: needs {needed:,.0f} uL plus {source.dead_volume_ul:,.0f} uL "
                f"dead volume, but {source.volume_ul:,.0f} uL is loaded (short by {short:,.0f} uL)"
            )

    for step in protocol.steps:
        for well, volume in zip(step.wells, step.volumes_ul, strict=True):
            if volume < setup.min_volume_ul:
                problems.append(f"{well}: {volume:g} uL of {step.stock} is below the "
                                f"{setup.min_volume_ul:g} uL minimum")
            if volume > setup.tip_max_volume_ul:
                problems.append(f"{well}: {volume:g} uL of {step.stock} is more than one "
                                f"{setup.tip_max_volume_ul:g} uL tip holds")

    for recipe in protocol.recipes:
        total = sum(recipe.volumes_ul.values())
        if total > setup.well_max_volume_ul:
            problems.append(f"{recipe.well}: {total:g} uL would overflow a "
                            f"{setup.well_max_volume_ul:g} uL well")

    if problems:
        raise PreflightError(problems)

