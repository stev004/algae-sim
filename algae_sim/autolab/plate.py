"""AutoLab culture controller for the plate screen (adapter ``algae-sim-plate``).

AutoLab's culture contract was written for reactors. This adapter presents a
96-well plate through it without changing AutoLab:

* **A well slot is a "reactor".** AutoLab's replicate reactors become replicate
  wells, and a batch round of experiments becomes one plate.
* **Nitrate and phosphate are controlled variables**, untracked: a well is dosed
  once, so there's nothing to hold a setpoint against and no tracking QC.
* **Dosed nutrient is a resource.** The device counts the nitrogen and phosphorus
  it *commanded* into each well and declares the metrics ``nitrogen_ug`` and
  ``phosphorus_ug`` (AutoLab ADR 0006), so a campaign can minimise them.
* **The well map rides on the acknowledgement** (``metadata``): plate number,
  physical well, layout and the commanded volumes, so the evidence records where
  every replicate really sat.

The device (``algae_sim.lab.screen.PlateScreen``) queues commands and has the
robot build the plate once every slot is filled (or, for a part plate, once
commands have stopped for a while). In AutoLab's simulated time that
is after every experiment in the round has sent its setpoints and before the
clock first moves. One consequence: AutoLab's optional t = 0 reading
(``culture_design.inoculation_reading``) can't be used here. AutoLab takes it per
experiment, straight after that experiment's own setpoints, while the rest of
the round is still queuing, so the plate isn't built yet. The device takes its
own t = 0 read after the build and reports ``inoculum_out_of_range`` as a fault
code; a campaign lists that code under ``culture_qc.contamination_fault_codes``
to fail the replicate.

The adapter does not choose experiments or read objectives or optimiser state,
and it never reads the plate's hidden truth: only acknowledgements, telemetry
and plate-reader absorbance cross this boundary.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol
from uuid import UUID

from autonomous_lab.culture.controller import (
    ControllerError,
    EnvironmentTelemetry,
    SafeStateAcknowledgement,
    SetpointAcknowledgement,
    SetpointCommand,
)
from autonomous_lab.culture.models import (
    ControlledVariable,
    CultureControllerCapabilities,
    ResourceMetric,
)
from autonomous_lab.domain.protocols import QuantityRange
from autonomous_lab.domain.quantities import QuantityValue

from algae_sim import __version__
from algae_sim.autolab.sensor import OdSample, ReactorODSensor, default_calibration
from algae_sim.lab.screen import (
    CONCENTRATION_UNIT,
    MASS_UNIT,
    NITRATE,
    PHOSPHATE,
    PlateScreen,
    ScreenError,
    ScreenSettings,
)

ADAPTER_NAME = "algae-sim-plate"
#: Device counter -> the objective metric it becomes. The masses are of the
#: element (N, P), which is how the stocks and the growth model count them.
RESOURCE_METRICS = {NITRATE: "nitrogen_ug", PHOSPHATE: "phosphorus_ug"}


class Clock(Protocol):
    def now(self) -> datetime: ...


class _UtcNow:
    def now(self) -> datetime:
        return datetime.now(UTC)


def _q(value: float, unit: str) -> QuantityValue:
    # Ten decimals: enough for a 0.5 mg/L step, and no float noise in the evidence.
    return QuantityValue(value=Decimal(str(round(value, 10))), unit=unit)


class PlateScreenController:
    def __init__(
        self, *, controller_id: str, settings: ScreenSettings, clock: Clock | None = None
    ) -> None:
        if not controller_id:
            raise ValueError("controller_id must not be empty")
        self._controller_id = controller_id
        self._clock: Clock = clock or _UtcNow()
        self.device = PlateScreen(settings)
        sensor_id = f"{controller_id}-od750"
        self._sensor = ReactorODSensor(
            sensor_id=sensor_id,
            source=self,
            calibration=default_calibration(
                sensor_id, calibrated_at=self._clock.now() - timedelta(days=1)
            ),
            clock=self._clock.now,
        )

    @property
    def controller_id(self) -> str:
        return self._controller_id

    async def capability_manifest(self) -> CultureControllerCapabilities:
        manifest = self.device.manifest()
        variables = {
            name: ControlledVariable(
                unit=v["unit"],
                range=QuantityRange(
                    minimum=_q(v["minimum"], v["unit"]),
                    maximum=_q(v["maximum"], v["unit"]),
                    resolution=_q(v["resolution"], v["unit"]),
                ),
                tracked=bool(v["tracked"]),
            )
            for name, v in manifest["controlled_variables"].items()
        }
        return CultureControllerCapabilities(
            controller_id=self._controller_id,
            device_type=manifest["device_type"],
            adapter_name=ADAPTER_NAME,
            adapter_version=__version__,
            firmware_version=manifest["firmware_version"],
            reactor_ids=frozenset(manifest["slots"]),
            controlled_variables=variables,
            resources=frozenset(manifest["resources"]),
            resource_metrics={
                name: ResourceMetric(metric=RESOURCE_METRICS[name], unit=unit)
                for name, unit in manifest["resources"].items()
            },
            maximum_hold_duration=_q(manifest["maximum_hold_h"], "hour"),
            is_simulated=bool(manifest["is_simulated"]),
            metadata={"layout": manifest["layout"], "seed": manifest["seed"]},
        )

    async def apply_setpoints(self, command: SetpointCommand) -> SetpointAcknowledgement:
        now = self._clock.now()
        await self.device.advance_to(now)

        def refused(code: str, message: str) -> SetpointAcknowledgement:
            return SetpointAcknowledgement(
                command_id=command.command_id,
                controller_id=self._controller_id,
                reactor_id=command.reactor_id,
                accepted=False,
                rejection_code=code,
                rejection_message=message,
                acknowledged_at=now,
            )

        try:
            # Names the device doesn't know pass through unconverted; it refuses them.
            setpoints = {
                name: float(
                    value.to(CONCENTRATION_UNIT).value
                    if name in (NITRATE, PHOSPHATE) else value.value
                )
                for name, value in command.setpoints.items()
            }
        except ValueError as exc:
            return refused("incompatible_units", str(exc))
        ack = self.device.queue(command.reactor_id, str(command.command_id), setpoints, now)
        if not ack.accepted:
            return refused(ack.rejection_code or "setpoint_rejected", ack.rejection_message or "")
        assert ack.applied is not None and ack.volumes_ul is not None
        return SetpointAcknowledgement(
            command_id=command.command_id,
            controller_id=self._controller_id,
            reactor_id=command.reactor_id,
            accepted=True,
            applied={name: _q(value, CONCENTRATION_UNIT) for name, value in ack.applied.items()},
            acknowledged_at=now,
            metadata={
                "plate": ack.plate,
                "well": ack.well,
                "layout": self.device.settings.layout,
                **{f"{stock}_ul": volume for stock, volume in ack.volumes_ul.items()},
            },
        )

    async def read_telemetry(self, reactor_id: str) -> EnvironmentTelemetry:
        now = self._clock.now()
        try:
            sample = await self.device.telemetry(reactor_id, now)
        except ScreenError as exc:
            raise ControllerError("unknown_reactor", str(exc)) from exc
        return EnvironmentTelemetry(
            controller_id=self._controller_id,
            reactor_id=reactor_id,
            sampled_at=now,
            applied={n: _q(v, CONCENTRATION_UNIT) for n, v in sample.applied.items()},
            consumption={n: _q(v, MASS_UNIT) for n, v in sample.dosed_ug.items()},
            faults=sample.faults,
            active_command_id=None if sample.command_id is None else UUID(sample.command_id),
        )

    async def enter_safe_state(self, reactor_id: str, reason: str) -> SafeStateAcknowledgement:
        """End the well's hold. A plate has nothing to switch off, so this always succeeds."""
        now = self._clock.now()
        await self.device.advance_to(now)
        held = await self.device.finish(reactor_id, reason, now)
        return SafeStateAcknowledgement(
            controller_id=self._controller_id,
            reactor_id=reactor_id,
            reason=reason,
            reached=True,
            acknowledged_at=now,
            detail=None if held else "no well was being held in this slot",
        )

    def culture_sensor(self) -> ReactorODSensor:
        """The plate reader, one well at a time (AutoLab's ``IntegratedCultureSensor``)."""
        return self._sensor

    async def sample_od(self, reactor_id: str) -> OdSample | None:
        reading = await self.device.read_od(reactor_id, self._clock.now())
        if reading is None:
            return None
        return OdSample(
            od750=reading.od750,
            saturated=reading.saturated,
            measured_at=reading.at,
            metadata={"plate": reading.plate, "well": reading.well,
                      "hold_elapsed_h": round(reading.elapsed_h, 6)},
        )


def create_plate_controller(
    *, controller_id: str, settings: Mapping[str, object], clock: object | None = None
) -> PlateScreenController:
    """Entry-point factory for AutoLab's ``autonomous_lab.culture_controllers`` group."""
    if clock is not None and not callable(getattr(clock, "now", None)):
        raise ControllerError("controller_clock_invalid", "clock must provide now()")
    try:
        screen_settings = ScreenSettings.from_mapping(settings)
    except ScreenError as exc:
        raise ControllerError("controller_settings_invalid", str(exc)) from exc
    return PlateScreenController(
        controller_id=controller_id,
        settings=screen_settings,
        clock=clock,  # type: ignore[arg-type]
    )
