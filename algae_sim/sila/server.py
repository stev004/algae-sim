"""The SiLA 2 server: three Features over one ``DeviceService``.

Every call goes through ``DeviceService.handle``, the same dispatcher the HTTP API
uses, so SiLA clients get exactly the device's rules. This module only translates:
SiLA parameters into the device's request bodies, and the device's refusals into
SiLA Defined Execution Errors, which a SiLA client can catch by name.

Only loopback and plaintext for now. The SiLA standard expects TLS between client
and server; that, and authentication, come before this runs on a network.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timedelta
from typing import Any

from sila2.framework.errors.undefined_execution_error import UndefinedExecutionError
from sila2.server import (
    MetadataDict,
    ObservableCommandInstanceWithIntermediateResponses,
    SilaServer,
)

from algae_sim import __version__
from algae_sim.device.core import DeviceError
from algae_sim.device.service import DeviceService
from algae_sim.sila.generated import culturecontrol as cc
from algae_sim.sila.generated import reactormonitoring as rm
from algae_sim.sila.generated import reactorsafety as rs

RunCultureInstance = ObservableCommandInstanceWithIntermediateResponses[
    cc.RunCulture_IntermediateResponses
]

# Faults that end a RunCulture early: latched trips need an operator before the
# culture's data means anything.
LATCHED_FAULTS = ("over_temperature_trip", "over_temperature_cutout_trip")
# In lockstep mode RunCulture moves device time itself, in steps of this size, so
# subscribers see progress rather than one jump.
LOCKSTEP_STEP_H = 0.5
PACED_POLL_S = 0.2


class _DeviceFeature:
    """Shared plumbing: call the device and turn its errors into SiLA errors."""

    device: DeviceService
    errors: dict[str, type[Exception]]

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            return self.device.handle(method, path, body or {})
        except DeviceError as exc:
            raise self.error(exc.code, str(exc)) from exc

    def error(self, code: str, message: str) -> Exception:
        if code in ("setpoint_out_of_device_range", "unknown_variable", "missing_variable"):
            code = "setpoint_out_of_range"
        name = "".join(part.title() for part in code.split("_"))  # reactor_owned → ReactorOwned
        name = {"NoActiveBatch": "NoCulture"}.get(name, name)
        if name in self.errors:
            return self.errors[name](message)
        return UndefinedExecutionError(f"{code}: {message}")


# Method and parameter names below are fixed by the Feature definitions (SiLA uses
# UpperCamelCase identifiers), so they don't follow PEP 8.


class CultureControlImpl(_DeviceFeature, cc.CultureControlBase):
    def __init__(self, parent_server: SilaServer, device: DeviceService) -> None:
        super().__init__(parent_server=parent_server)
        self.device = device
        self.errors = {
            "UnknownReactor": cc.UnknownReactor,
            "SetpointOutOfRange": cc.SetpointOutOfRange,
            "ReactorOwned": cc.ReactorOwned,
            "ProtectionLatched": cc.ProtectionLatched,
            "CommandIdReused": cc.CommandIdReused,
        }

    def get_ReactorIds(self, *, metadata: MetadataDict) -> list[str]:
        return list(self.call("GET", "/v1/manifest")["reactor_ids"])

    def _apply(self, reactor_id: str, body: dict[str, Any]) -> dict[str, Any]:
        ack = self.call("POST", f"/v1/reactors/{reactor_id}/setpoints", body)
        if not ack["accepted"]:
            # A refusal is a normal device answer over HTTP; in SiLA it is an error.
            raise self.error(ack["rejection_code"], ack["rejection_message"])
        return ack

    def ApplySetpoints(
        self, ReactorId: str, CommandId: str, ExperimentId: str, Owner: str,
        Temperature: float, LightIntensity: float, Ph: float, *, metadata: MetadataDict,
    ) -> cc.ApplySetpoints_Responses:
        ack = self._apply(ReactorId, _body(CommandId, ExperimentId, Owner,
                                           Temperature, LightIntensity, Ph))
        return cc.ApplySetpoints_Responses(
            HoldNumber=int(ack["hold_number"]), Duplicate=bool(ack.get("duplicate", False))
        )

    def RunCulture(
        self, ReactorId: str, CommandId: str, ExperimentId: str, Owner: str,
        Temperature: float, LightIntensity: float, Ph: float, DurationHours: float,
        *, metadata: MetadataDict,
        instance: RunCultureInstance,
    ) -> cc.RunCulture_Responses:
        """Start (or, for a resent CommandId, rejoin) a hold and follow it to the end.

        Resending the same CommandId after a dropped connection doesn't start a second
        culture: the device answers "duplicate" and this follows the hold already
        running, from wherever it has got to.
        """
        instance.begin_execution()
        if not math.isfinite(DurationHours) or DurationHours <= 0:
            raise UndefinedExecutionError("DurationHours must be a positive number of hours")
        # The duration is part of the command: resending this ID with another
        # duration would otherwise rejoin the hold and end it at the new time.
        body = _body(CommandId, ExperimentId, Owner, Temperature, LightIntensity, Ph)
        body["plan"] = run_plan(DurationHours)
        ack = self._apply(ReactorId, body)
        target = datetime.fromisoformat(ack["acknowledged_at"]) + timedelta(hours=DurationHours)
        while True:
            elapsed = self._check_still_ours(ReactorId, CommandId)
            instance.progress = min(1.0, elapsed / DurationHours)  # SiLA progress is 0..1
            instance.send_intermediate_response(
                cc.RunCulture_IntermediateResponses(ElapsedHours=elapsed)
            )
            now = datetime.fromisoformat(self.call("GET", "/v1/clock")["device_time"])
            if now >= target:
                break
            if self.device.mode == "lockstep":
                step = min(target, now + timedelta(hours=LOCKSTEP_STEP_H))
                self.call("POST", "/v1/clock/advance", {"to": step.isoformat()})
            else:
                remaining_s = (target - now).total_seconds() / self.device.speed
                instance.estimated_remaining_time = timedelta(seconds=remaining_s)
                time.sleep(min(PACED_POLL_S, remaining_s))
        return self.finish(ReactorId, CommandId)

    def finish(self, reactor_id: str, command_id: str) -> cc.RunCulture_Responses:
        """Check the hold is still ours, read the result and make it safe, atomically.

        Under the device lock, so another client can't slip a new hold in between:
        otherwise this run could report the new culture's readings as its own and
        then stop that culture.
        """
        with self.device.lock:
            self._check_still_ours(reactor_id, command_id)
            od = self.call("GET", f"/v1/reactors/{reactor_id}/od")
            telemetry = self.call("GET", f"/v1/reactors/{reactor_id}/telemetry")
            self.call("POST", f"/v1/reactors/{reactor_id}/safe-state",
                      {"reason": f"RunCulture {command_id} complete"})
        return cc.RunCulture_Responses(
            Od750=float(od["od750"]),
            EnergyKwh=float(telemetry["consumption"]["energy"]),
            Co2Grams=float(telemetry["consumption"]["co2"]),
            Faults=list(telemetry["faults"]),
        )

    def _check_still_ours(self, reactor_id: str, command_id: str) -> float:
        """Hours into our hold; HoldInterrupted if it is no longer running as ours."""
        status = self.call("GET", "/v1/status")["reactors"][reactor_id]
        if status["state"] != "holding" or status.get("command_id") != command_id:
            raise cc.HoldInterrupted(
                f"{reactor_id} is now {status['state']}"
                + ("" if status.get("command_id") == command_id
                   else f" under command {status.get('command_id')}")
            )
        telemetry = self.call("GET", f"/v1/reactors/{reactor_id}/telemetry")
        latched = [f for f in telemetry["faults"] if f in LATCHED_FAULTS]
        if latched:
            raise cc.HoldInterrupted(
                f"protection latched on {reactor_id} ({', '.join(latched)}); "
                "an operator must inspect and release it"
            )
        return float(telemetry["hold_elapsed_h"])


class ReactorSafetyImpl(_DeviceFeature, rs.ReactorSafetyBase):
    def __init__(self, parent_server: SilaServer, device: DeviceService) -> None:
        super().__init__(parent_server=parent_server)
        self.device = device
        self.errors = {"UnknownReactor": rs.UnknownReactor}

    def EnterSafeState(
        self, ReactorId: str, Reason: str, *, metadata: MetadataDict
    ) -> rs.EnterSafeState_Responses:
        ack = self.call("POST", f"/v1/reactors/{ReactorId}/safe-state", {"reason": Reason})
        return rs.EnterSafeState_Responses(Reached=bool(ack["reached"]))

    def Release(
        self, ReactorId: str, Reason: str, *, metadata: MetadataDict
    ) -> rs.Release_Responses:
        ack = self.call("POST", f"/v1/reactors/{ReactorId}/release", {"reason": Reason})
        return rs.Release_Responses(Released=bool(ack["released"]))


class ReactorMonitoringImpl(_DeviceFeature, rm.ReactorMonitoringBase):
    def __init__(self, parent_server: SilaServer, device: DeviceService) -> None:
        super().__init__(parent_server=parent_server)
        self.device = device
        self.errors = {"UnknownReactor": rm.UnknownReactor, "NoCulture": rm.NoCulture}
        self.update_BankStatus(self._bank_status())
        self.run_periodically(lambda: self.update_BankStatus(self._bank_status()),
                              delay_seconds=1)

    def _bank_status(self) -> list[tuple[str, str, str, float]]:
        reactors = self.call("GET", "/v1/status")["reactors"]
        return [
            (rid, r["state"], r.get("owner") or "", float(r.get("hold_elapsed_h", 0.0)))
            for rid, r in reactors.items()
        ]

    def get_DeviceTime(self, *, metadata: MetadataDict) -> str:
        return str(self.call("GET", "/v1/clock")["device_time"])

    def GetTelemetry(
        self, ReactorId: str, *, metadata: MetadataDict
    ) -> rm.GetTelemetry_Responses:
        t = self.call("GET", f"/v1/reactors/{ReactorId}/telemetry")
        measured = t["measured"]
        return rm.GetTelemetry_Responses(
            Temperature=_nan_if_none(measured["temperature"]),
            Ph=_nan_if_none(measured["ph"]),
            ElapsedHours=float(t["hold_elapsed_h"]),
            EnergyKwh=float(t["consumption"]["energy"]),
            Co2Grams=float(t["consumption"]["co2"]),
            ProtectionTripped=bool(t["protection_tripped"]),
            Faults=list(t["faults"]),
        )

    def ReadOd750(
        self, ReactorId: str, *, metadata: MetadataDict
    ) -> rm.ReadOd750_Responses:
        reading = self.call("GET", f"/v1/reactors/{ReactorId}/od")
        return rm.ReadOd750_Responses(
            Od750=float(reading["od750"]), Saturated=bool(reading["saturated"])
        )


class ReactorBankServer(SilaServer):
    """A SiLA 2 server for one reactor-bank device."""

    def __init__(self, device: DeviceService, *, server_uuid: str | None = None) -> None:
        super().__init__(
            server_name="algae-sim reactor bank",
            server_type="PhotobioreactorBank",
            server_description=(
                "Simulated bank of algae photobioreactors with local control. "
                "Illustrative model, not a real instrument."
            ),
            server_version=_sila_version(__version__),
            server_vendor_url="https://github.com/stev004/algae-sim",
            server_uuid=server_uuid,
        )
        self.culture_control = CultureControlImpl(self, device)
        self.set_feature_implementation(cc.CultureControlFeature, self.culture_control)
        self.set_feature_implementation(rs.ReactorSafetyFeature, ReactorSafetyImpl(self, device))
        self.set_feature_implementation(
            rm.ReactorMonitoringFeature, ReactorMonitoringImpl(self, device)
        )


def _body(command_id: str, experiment_id: str, owner: str,
          temperature: float, light: float, ph: float) -> dict[str, Any]:
    return {
        "command_id": command_id,
        "experiment_id": experiment_id,
        "owner": owner,
        "setpoints": {"temperature": temperature, "light_intensity": light, "ph": ph},
    }


def run_plan(duration_h: float) -> str:
    """How a RunCulture's duration is recorded in the device command."""
    return f"RunCulture duration_h={float(duration_h)!r}"


def _nan_if_none(value: float | None) -> float:
    return math.nan if value is None else float(value)


def _sila_version(version: str) -> str:
    """SiLA wants MAJOR.MINOR or MAJOR.MINOR.PATCH, digits only."""
    return ".".join(part for part in version.split(".")[:3] if part.isdigit()) or "0.0"
