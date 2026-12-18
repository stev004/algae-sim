"""Run the plate screen as an AutoLab culture campaign and read back what it recorded.

    AutoLab optimiser ──24 recipes a round──▶ plate device ──▶ robot builds one plate
          ▲                                                      │ 4 wells per recipe,
          │                                                      ▼ shuffled over the plate
     observation ◀── QC per well ◀── OD750 reads at 24, 48, 72 h ◀── incubator

AutoLab proposes nitrate and phosphate levels; ``algae_sim.autolab.plate`` is the
adapter; the device (``algae_sim.lab.screen``) owns the robot, layout and reader.
This module only starts the campaign and reads AutoLab's own evidence records
afterwards, so everything it reports is something AutoLab stored.

Run:  uv run python -m algae_sim.autolab.plate_campaign --output-dir runs/plate-screen

No optimiser-against-grid claim is made here. Two nutrients with saturating
responses are what one gridded plate already maps, and with three objectives
most conditions are trade-offs rather than winners (see docs/plans/liquid-handling.md).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "configs" / "plate-screen.yaml"
POLICY = ROOT / "configs" / "plate-policy.yaml"


@dataclass(frozen=True, slots=True)
class WellRecord:
    """One replicate well, as AutoLab's evidence has it."""

    slot: str
    plate: int
    well: str
    final_od750: float | None  # None: the last read failed (e.g. an empty well)
    faults: tuple[str, ...]
    passed_qc: bool
    failed_checks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConditionRecord:
    """One experiment: a recipe AutoLab proposed, in its replicate wells."""

    index: int  # 0-based position in the campaign
    plate: int
    nitrate_mg_l: float  # as the device applied it
    phosphate_mg_l: float
    disposition: str
    final_od750: float | None  # mean of QC-passed wells; None if QC failed
    nitrogen_ug: float | None
    phosphorus_ug: float | None
    wells: tuple[WellRecord, ...]

    @property
    def usable(self) -> bool:
        return self.final_od750 is not None


@dataclass(frozen=True, slots=True)
class ScreenRun:
    conditions: tuple[ConditionRecord, ...]
    #: The device's own log (plates started with their well maps, builds, t = 0 reads).
    device_log: tuple[dict[str, Any], ...]

    def plate(self, number: int) -> tuple[ConditionRecord, ...]:
        return tuple(c for c in self.conditions if c.plate == number)

    @property
    def plates(self) -> tuple[int, ...]:
        return tuple(sorted({c.plate for c in self.conditions}))


def run_screen(
    output_dir: Path, *, config: Path = CONFIG, policy: Path = POLICY, name: str = "plate-screen"
) -> ScreenRun:
    """Run the campaign in ``output_dir`` (database and evidence kept there)."""
    from autonomous_lab.campaigns.culture_service import CultureCampaignService, installed_rig
    from autonomous_lab.campaigns.loader import load_culture_campaign, load_culture_policy
    from autonomous_lab.storage import Database, Storage

    output_dir.mkdir(parents=True, exist_ok=True)
    database = output_dir / "autolab.sqlite3"
    for stale in (database, *output_dir.glob("autolab.sqlite3-*")):
        stale.unlink(missing_ok=True)
    storage = Storage(Database(database))
    storage.initialize()
    devices: list[Any] = []

    async def rig(campaign_config, clock):  # type: ignore[no-untyped-def]
        built = await installed_rig(campaign_config, clock)
        devices.append(built.controller.device)  # only to copy the device's log out
        return built

    service = CultureCampaignService(
        storage,
        policy=load_culture_policy(policy),
        optimizer_root=output_dir / "optimizer",
        artifact_root=output_dir / "artifacts",
        prefer_gp=False,
        rig_factory=rig,
    )
    campaign_id = service.create(
        load_culture_campaign(config), campaign_id=uuid5(NAMESPACE_URL, f"algae-sim:{name}")
    )
    asyncio.run(service.run(campaign_id))
    storage.database.engine.dispose()
    log = tuple(event for device in devices for event in device.log)
    return ScreenRun(conditions=read_conditions(output_dir), device_log=log)


def read_conditions(output_dir: Path) -> tuple[ConditionRecord, ...]:
    """Every experiment's evidence record, in campaign order."""
    db = sqlite3.connect(output_dir / "autolab.sqlite3")
    try:
        rows = db.execute(
            "select e.ordinal, a.uri from experiments e join artifacts a "
            "on a.experiment_id = e.id where a.kind = 'culture_run_record' order by e.ordinal"
        ).fetchall()
    finally:
        db.close()
    return tuple(
        _condition(ordinal, json.loads(_artifact_path(output_dir, uri).read_text()))
        for ordinal, uri in rows
    )


def _artifact_path(output_dir: Path, uri: str) -> Path:
    path = Path(uri.removeprefix("file://"))
    return path if path.is_absolute() else output_dir / "artifacts" / path


def _condition(ordinal: int, record: dict[str, Any]) -> ConditionRecord:
    replicates = record["evidence"]["replicates"]
    qc = {item["reactor_id"]: item for item in record["qc_report"]["replicates"]}
    wells = []
    for replicate in replicates:
        ack = replicate["acknowledgement"]
        last = replicate["readings"][-1]["measurement"] if replicate["readings"] else None
        report = qc[replicate["reactor_id"]]
        wells.append(WellRecord(
            slot=replicate["reactor_id"],
            plate=int(ack["metadata"]["plate"]),
            well=str(ack["metadata"]["well"]),
            final_od750=None if last is None else float(last["raw_value"]),
            faults=tuple(sorted({f for t in replicate["telemetry"] for f in t["faults"]})),
            passed_qc=bool(report["passed"]),
            failed_checks=tuple(c["code"] for c in report["checks"] if not c["passed"]),
        ))
    applied = replicates[0]["acknowledgement"]["applied"]
    metrics = record.get("metrics")

    def metric(name: str) -> float | None:
        if not metrics:
            return None
        value = metrics["final_od750"] if name == "final_od750" else metrics["resources"][name]
        return float(value["value"])

    return ConditionRecord(
        index=ordinal,
        plate=wells[0].plate,
        nitrate_mg_l=float(applied["nitrate"]["value"]),
        phosphate_mg_l=float(applied["phosphate"]["value"]),
        disposition=record["disposition"],
        final_od750=metric("final_od750"),
        nitrogen_ug=metric("nitrogen_ug"),
        phosphorus_ug=metric("phosphorus_ug"),
        wells=tuple(wells),
    )


# -- reporting ---------------------------------------------------------------------


def pareto(conditions: tuple[ConditionRecord, ...]) -> list[ConditionRecord]:
    """Conditions no other usable condition beats on all three objectives at once."""
    usable = [c for c in conditions if c.usable]

    def beats(a: ConditionRecord, b: ConditionRecord) -> bool:
        no_worse = (a.final_od750 >= b.final_od750 and a.nitrogen_ug <= b.nitrogen_ug  # type: ignore[operator]
                    and a.phosphorus_ug <= b.phosphorus_ug)  # type: ignore[operator]
        better = (a.final_od750 > b.final_od750 or a.nitrogen_ug < b.nitrogen_ug  # type: ignore[operator]
                  or a.phosphorus_ug < b.phosphorus_ug)  # type: ignore[operator]
        return no_worse and better

    return [c for c in usable if not any(beats(other, c) for other in usable)]


def report(run: ScreenRun) -> str:
    lines = []
    for number in run.plates:
        conditions = run.plate(number)
        built = next(e for e in run.device_log
                     if e["event"] == "plate_built" and e["plate"] == number)
        wells = [w for c in conditions for w in c.wells]
        failed = [w for w in wells if not w.passed_qc]
        usable = [c for c in conditions if c.usable]
        lines.append(
            f"plate {number}: {len(conditions)} recipes in {len(wells)} wells, built in one "
            f"pass ({built['steps']} head movements, {built['tips']} tips); "
            f"{len(usable)} of {len(conditions)} recipes usable"
        )
        for w in failed:
            why = ", ".join(w.failed_checks)
            fault = f" (device fault: {', '.join(w.faults)})" if w.faults else ""
            lines.append(f"    {w.slot} in well {w.well} failed QC: {why}{fault}")
        for c in conditions:
            if not c.usable:
                lines.append(f"    recipe {c.index} not used: {c.disposition}, "
                             f"{sum(w.passed_qc for w in c.wells)} of {len(c.wells)} wells passed")
    example = run.conditions[0]
    where = ", ".join(f"{w.slot} -> {w.well}" for w in example.wells)
    lines.append(f"layout on record, e.g. recipe 0 (plate {example.plate}): {where}")
    usable = [c for c in run.conditions if c.usable]
    best = max(usable, key=lambda c: c.final_od750 or 0.0)
    lines.append(
        f"highest OD750 {best.final_od750:.2f} at {best.nitrate_mg_l:g} mg N/L and "
        f"{best.phosphate_mg_l:g} mg P/L ({best.nitrogen_ug:g} ug N, {best.phosphorus_ug:g} ug P "
        "per well)"
    )
    front = pareto(run.conditions)
    lines.append(
        f"{len(front)} of {len(usable)} usable recipes are on the three-way trade-off front: "
        "more growth costs more nutrient almost everywhere, so there is no single winner"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output-dir", type=Path, default=Path("runs/plate-screen"))
    args = parser.parse_args(argv)
    logging.getLogger("optuna").setLevel(logging.WARNING)
    import optuna

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    print(report(run_screen(args.output_dir)))
    print(f"evidence: {args.output_dir}/artifacts (one record per recipe), "
          f"{args.output_dir}/autolab.sqlite3")


if __name__ == "__main__":
    main()
