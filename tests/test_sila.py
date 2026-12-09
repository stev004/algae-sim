"""The SiLA 2 front door, driven by the SDK's own client. Skipped without the extra."""

import logging
import math
import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest

pytest.importorskip("sila2")

from sila2.client import SilaClient
from sila2.framework.errors.defined_execution_error import DefinedExecutionError
from sila2.framework.errors.sila_connection_error import SilaConnectionError

from algae_sim.device.core import DeviceSettings
from algae_sim.device.service import DeviceService
from algae_sim.sila.server import ReactorBankServer, run_plan

START = datetime(2026, 11, 1, 8, tzinfo=UTC)
SETPOINTS = (30.0, 150.0, 7.5)
FEATURES = Path(__file__).resolve().parents[1] / "algae_sim/sila"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def bank():
    """A lockstep device with its SiLA server, and a client connected to it."""
    logging.getLogger("sila2").setLevel(logging.CRITICAL)  # refusals are expected here
    device = DeviceService(DeviceSettings(), start_time=START)
    server = ReactorBankServer(device)
    port = free_port()
    server.start_insecure("127.0.0.1", port, enable_discovery=False)
    client = SilaClient("127.0.0.1", port, insecure=True)
    yield device, client
    server.stop()


def refused(call, *args) -> str:
    """Call and return the Defined Execution Error's identifier."""
    with pytest.raises(DefinedExecutionError) as err:
        call(*args)
    return err.value.identifier


def test_server_advertises_its_features(bank):
    _, client = bank
    features = client.SiLAService.ImplementedFeatures.get()
    assert {f.split("/")[2] for f in features} >= {
        "SiLAService", "CultureControl", "ReactorSafety", "ReactorMonitoring"
    }
    assert client.CultureControl.ReactorIds.get() == ["reactor-1", "reactor-2", "reactor-3"]


def test_resending_a_command_id_starts_nothing_new(bank):
    device, client = bank
    first = client.CultureControl.ApplySetpoints("reactor-1", "c1", "e1", "alice", *SETPOINTS)
    again = client.CultureControl.ApplySetpoints("reactor-1", "c1", "e1", "alice", *SETPOINTS)
    assert (first.HoldNumber, first.Duplicate) == (0, False)
    assert (again.HoldNumber, again.Duplicate) == (0, True)
    assert device.core.holds["reactor-1"] == 1


def test_device_refusals_arrive_as_named_sila_errors(bank):
    _, client = bank
    apply = client.CultureControl.ApplySetpoints
    apply("reactor-1", "c1", "e1", "alice", *SETPOINTS)
    assert refused(apply, "reactor-1", "c2", "e1", "bob", *SETPOINTS) == "ReactorOwned"
    assert refused(apply, "reactor-1", "c1", "e1", "alice", 31.0, 150.0, 7.5) == "CommandIdReused"
    assert refused(apply, "reactor-2", "c3", "e1", "alice", 80.0, 150.0, 7.5) == (
        "SetpointOutOfRange"
    )
    assert refused(apply, "reactor-9", "c4", "e1", "alice", *SETPOINTS) == "UnknownReactor"
    assert refused(client.ReactorMonitoring.GetTelemetry, "reactor-3") == "NoCulture"


def test_run_culture_follows_the_hold_then_makes_it_safe(bank):
    device, client = bank
    run = client.CultureControl.RunCulture("reactor-2", "r1", "e1", "alice", *SETPOINTS, 6.0)
    updates = run.subscribe_to_intermediate_responses()
    deadline = time.monotonic() + 30
    while not run.done and time.monotonic() < deadline:
        time.sleep(0.02)
    result = run.get_responses()
    assert result.Od750 > 0.16  # started at OD 0.16 (0.05 g/L) and grew
    assert result.EnergyKwh > 0 and result.Co2Grams >= 0 and result.Faults == []
    seen = [u.ElapsedHours for u in updates]
    assert seen and seen == sorted(seen)  # progress only moves forward
    status = device.core.status()["reactors"]["reactor-2"]
    assert status["state"] == "safe" and status["hold_elapsed_h"] == pytest.approx(6.0)


def test_rejoining_a_hold_someone_made_safe_is_reported_as_interrupted(bank):
    device, client = bank
    # A run started this hold, then the client lost its connection...
    device.handle("POST", "/v1/reactors/reactor-1/setpoints", {
        "command_id": "r1", "experiment_id": "e1", "owner": "alice",
        "setpoints": {"temperature": 30.0, "light_intensity": 150.0, "ph": 7.5},
        "plan": run_plan(4.0),
    })
    client.ReactorSafety.EnterSafeState("reactor-1", "bob saw smoke")  # anyone may do this
    # ...and resends the same run, which must not report the hold as finished.
    run = client.CultureControl.RunCulture("reactor-1", "r1", "e1", "alice", *SETPOINTS, 4.0)
    deadline = time.monotonic() + 10
    while not run.done and time.monotonic() < deadline:
        time.sleep(0.02)
    with pytest.raises(DefinedExecutionError) as err:
        run.get_responses()
    assert err.value.identifier == "HoldInterrupted"


def test_release_frees_the_reactor_for_another_client(bank):
    _, client = bank
    client.CultureControl.ApplySetpoints("reactor-1", "c1", "e1", "alice", *SETPOINTS)
    assert client.ReactorSafety.Release("reactor-1", "inspected, fine").Released
    second = client.CultureControl.ApplySetpoints("reactor-1", "c2", "e1", "bob", *SETPOINTS)
    assert second.HoldNumber == 1


def test_telemetry_reports_readings_not_the_simulators_truth(bank):
    _, client = bank
    client.CultureControl.ApplySetpoints("reactor-1", "c1", "e1", "alice", *SETPOINTS)
    t = client.ReactorMonitoring.GetTelemetry("reactor-1")
    assert set(t._fields) == {"Temperature", "Ph", "ElapsedHours", "EnergyKwh", "Co2Grams",
                              "ProtectionTripped", "Faults"}
    assert math.isnan(t.Temperature) or 15 < t.Temperature < 45
    od = client.ReactorMonitoring.ReadOd750("reactor-1")
    assert od.Od750 >= 0 and od.Saturated is False


def test_bank_status_property_follows_the_device(bank):
    _, client = bank
    client.CultureControl.ApplySetpoints("reactor-3", "c1", "e1", "alice", *SETPOINTS)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        bank_status = client.ReactorMonitoring.BankStatus.get()
        states = {r.ReactorId: (r.State, r.Owner) for r in bank_status}
        if states["reactor-3"] == ("holding", "alice"):
            break
        time.sleep(0.2)
    assert states["reactor-3"] == ("holding", "alice")
    assert states["reactor-1"] == ("idle", "")


def test_generated_code_matches_the_feature_definitions():
    """Edit features/*.sila.xml, then run scripts/generate_sila.sh; never the reverse."""
    for source in (FEATURES / "features").glob("*.sila.xml"):
        generated = FEATURES / "generated" / source.stem.split(".")[0].lower() / source.name
        assert _canonical(generated) == _canonical(source), f"regenerate {source.name}"


def _canonical(path: Path) -> bytes:
    """The XML's content, ignoring the code generator's reformatting."""
    from lxml import etree

    root = etree.parse(str(path), etree.XMLParser(remove_blank_text=True)).getroot()
    for node in root.iter():
        if node.text is not None:
            node.text = " ".join(node.text.split())
    return etree.tostring(root, method="c14n")


def test_device_serve_opens_a_sila_front_door(tmp_path):
    """The CLI path: one device process, HTTP and SiLA 2 on the same state."""
    http_port, sila_port = free_port(), free_port()
    proc = subprocess.Popen(
        [sys.executable, "-m", "algae_sim", "device", "serve", "--port", str(http_port),
         "--sila-port", str(sila_port), "--state", str(tmp_path)],  # TLS by default
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        for line in proc.stdout:
            if "SiLA 2 server" in line:
                break
        ca = (tmp_path / "sila-tls" / "server.crt").read_bytes()
        client = SilaClient("127.0.0.1", sila_port, root_certs=ca)
        client.CultureControl.ApplySetpoints("reactor-1", "c1", "e1", "alice", *SETPOINTS)
        held = client.ReactorMonitoring.GetTelemetry("reactor-1")
        assert held.ElapsedHours == 0.0
    finally:
        proc.terminate()
        proc.wait(timeout=10)
    # The hold went through the device's own persistence, so a restart restores it.
    restored = DeviceService(DeviceSettings(), state_dir=tmp_path)
    assert restored.core.status()["reactors"]["reactor-1"]["owner"] == "alice"


def test_tls_credentials_survive_a_restart(tmp_path):
    """Same key, certificate and UUID next time, so clients needn't re-trust it."""
    from algae_sim.sila import tls

    first = tls.load_or_create(tmp_path, "127.0.0.1")
    again = tls.load_or_create(tmp_path, "127.0.0.1")
    assert first == again
    assert (tmp_path / tls.KEY_FILE).stat().st_mode & 0o077 == 0  # key: owner only


def test_tls_server_accepts_a_client_that_trusts_it_and_no_other(tmp_path):
    from algae_sim.sila import tls

    creds = tls.load_or_create(tmp_path, "127.0.0.1")
    device = DeviceService(DeviceSettings(), start_time=START)
    server = ReactorBankServer(device, server_uuid=creds.server_uuid)
    port = free_port()
    server.start("127.0.0.1", port, private_key=creds.private_key,
                 cert_chain=creds.certificate, enable_discovery=False)
    try:
        trusted = SilaClient("127.0.0.1", port, root_certs=creds.certificate)
        assert str(trusted.SiLAService.ServerUUID.get()) == creds.server_uuid
        other = tls.load_or_create(tmp_path / "someone-else", "127.0.0.1").certificate
        with pytest.raises(SilaConnectionError):  # TLS handshake fails: wrong certificate
            SilaClient("127.0.0.1", port, root_certs=other)
    finally:
        server.stop()


def test_resending_a_run_with_another_duration_is_refused(bank):
    _, client = bank
    first = client.CultureControl.RunCulture("reactor-1", "r1", "e1", "alice", *SETPOINTS, 6.0)
    wait(first)
    first.get_responses()
    again = client.CultureControl.RunCulture("reactor-1", "r1", "e1", "alice", *SETPOINTS, 2.0)
    wait(again)
    with pytest.raises(DefinedExecutionError) as err:
        again.get_responses()
    assert err.value.identifier == "CommandIdReused"


def test_a_run_never_finalises_a_hold_that_replaced_it():
    """The owner replaces the hold just before the run reads its result."""
    from sila2.framework.errors.defined_execution_error import DefinedExecutionError as Err

    device = DeviceService(DeviceSettings(), start_time=START)
    server = ReactorBankServer(device)  # not started: call the implementation directly
    body = {"command_id": "run", "experiment_id": "e1", "owner": "alice",
            "setpoints": {"temperature": 30.0, "light_intensity": 150.0, "ph": 7.5}}
    device.handle("POST", "/v1/reactors/reactor-1/setpoints", body)
    device.handle("POST", "/v1/reactors/reactor-1/setpoints", {**body, "command_id": "new"})
    with pytest.raises(Err) as err:
        server.culture_control.finish("reactor-1", "run")
    assert err.value.identifier == "HoldInterrupted"
    status = device.core.status()["reactors"]["reactor-1"]
    assert status["state"] == "holding" and status["command_id"] == "new"  # left alone


def wait(run, seconds=30):
    deadline = time.monotonic() + seconds
    while not run.done and time.monotonic() < deadline:
        time.sleep(0.02)
