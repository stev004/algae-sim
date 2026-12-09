"""Drive the reactor bank over SiLA 2, the way a lab scheduler would.

Start a device with a SiLA front door, then run this in another terminal:

    uv run python -m algae_sim device serve --speed 3600 --sila-port 50052
    uv run python scripts/sila_demo.py --port 50052

The connection is TLS: the device made a self-signed certificate on first start
(runs/sila-tls/server.crt without --state), and the demo trusts exactly that one.

It lists the server's Features, starts a 12-hour culture with the observable
RunCulture command and prints its progress, then shows the device refusing a
second client and an out-of-range setpoint by name. Simulated reactor; the numbers
are illustrative.
"""

from __future__ import annotations

import argparse
import time
import uuid
from pathlib import Path

from sila2.client import SilaClient
from sila2.framework.errors.defined_execution_error import DefinedExecutionError


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=50052)
    parser.add_argument("--hours", type=float, default=12.0)
    parser.add_argument("--ca", type=Path, default=Path("runs/sila-tls/server.crt"),
                        help="the device's certificate to trust")
    parser.add_argument("--insecure", action="store_true",
                        help="for a device started with --sila-insecure")
    args = parser.parse_args()

    if args.insecure:
        client = SilaClient(args.host, args.port, insecure=True)
    else:
        client = SilaClient(args.host, args.port, root_certs=args.ca.read_bytes())
    print(f"connected to {client.SiLAService.ServerName.get()}")
    for feature in client.SiLAService.ImplementedFeatures.get():
        print(f"  feature {feature}")
    reactors = client.CultureControl.ReactorIds.get()
    print(f"  reactors {reactors}")

    run_id = f"demo-{uuid.uuid4().hex[:8]}"
    reactor = reactors[0]
    print(f"\nRunCulture on {reactor}: 30 °C, 150 µmol/m²/s, pH 7.5 for {args.hours:g} h")
    run = client.CultureControl.RunCulture(
        reactor, run_id, run_id, "sila-demo", 30.0, 150.0, 7.5, args.hours
    )
    updates = run.subscribe_to_intermediate_responses()
    updates.add_callback(lambda u: print(f"  {u.ElapsedHours:6.2f} h"))
    while not run.done:
        time.sleep(0.1)
    updates.cancel()
    try:
        result = run.get_responses()
    except DefinedExecutionError as err:
        print(f"  ended early: {err.identifier}: {err.message}")
        return
    print(f"  done: OD750 {result.Od750:.3f}, energy {result.EnergyKwh:.3f} kWh, "
          f"CO2 {result.Co2Grams:.2f} g, faults {result.Faults or 'none'}")

    print("\nTwo things the device refuses, by name:")
    apply = client.CultureControl.ApplySetpoints
    apply(reactor, f"{run_id}-a", run_id, "sila-demo", 30.0, 150.0, 7.5)
    attempts = [
        ("another client takes over", (reactor, f"{run_id}-b", "intruder", 30.0)),
        ("temperature out of range", (reactors[1], f"{run_id}-c", "sila-demo", 80.0)),
    ]
    for label, (target, command_id, owner, temperature) in attempts:
        try:
            apply(target, command_id, run_id, owner, temperature, 150.0, 7.5)
            print(f"  {label}: accepted?!")
        except DefinedExecutionError as err:
            print(f"  {label}: {err.identifier}")
    client.ReactorSafety.EnterSafeState(reactor, "demo finished")
    print(f"\n{reactor} made safe")


if __name__ == "__main__":
    main()
