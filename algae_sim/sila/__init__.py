"""SiLA 2 front door for the reactor-bank device (needs the ``sila`` extra).

SiLA 2 is the lab-automation industry's open standard for talking to instruments:
gRPC underneath, capabilities described as Features in XML. This package exposes
the same ``DeviceService`` as the HTTP API, so every rule (ownership, idempotent
command IDs, latched protection, persistence) is the device's own, not re-implemented.

* ``features/*.sila.xml``: the Feature definitions, written by hand.
* ``generated/``: Python code made from them by ``sila2-codegen`` (see
  ``scripts/generate_sila.sh``); don't edit it.
* ``server.py``: the feature implementations and the server.

The core ``algae_sim`` package stays standard-library only; nothing outside this
package imports ``sila2``.
"""
