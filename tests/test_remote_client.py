"""DeviceClient's hidden reconnect must never turn "maybe landed" into "never sent"."""

import json
import socket
import threading

import pytest

from algae_sim.autolab.remote import DeviceClient, NoReply


def _read_request(conn: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            return b""
        data += chunk
    head, _, body = data.partition(b"\r\n\r\n")
    length = 0
    for line in head.split(b"\r\n"):
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    while len(body) < length:
        body += conn.recv(4096)
    return head


class OneShotDevice:
    """Answers the first request, swallows the second (applied, reply lost), then dies.

    After the second request it stops listening, so the client's reconnect is
    refused: exactly a device that took the command and then went away.
    """

    def __init__(self) -> None:
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen()
        self.port = self.listener.getsockname()[1]
        self.received: list[bytes] = []
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        conn, _ = self.listener.accept()
        with conn:
            self.received.append(_read_request(conn))
            body = json.dumps({"ok": True}).encode()
            conn.sendall(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode()
                + body
            )
            self.received.append(_read_request(conn))  # applied; no reply ever sent
            self.listener.close()  # the device goes away before replying


def test_reconnect_refused_after_a_lost_reply_is_still_no_reply():
    device = OneShotDevice()
    client = DeviceClient(f"http://127.0.0.1:{device.port}", timeout_s=2.0)
    assert client.request("GET", "/v1/clock") == {"ok": True}

    with pytest.raises(NoReply):
        # The device received this request. Reporting Unreachable would tell the
        # caller nothing was sent, which would make a resend look safe.
        client.request("POST", "/v1/reactors/reactor-1/setpoints", {"command_id": "c1"})
    device.thread.join(timeout=2)
    assert len(device.received) == 2
    assert client.requests_sent == 3  # two that reached the device, one refused reconnect
