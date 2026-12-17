import io
import json
import os
from pathlib import Path
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from ocdeck.broker import Broker
from ocdeck.langdock import NativeHost, focus

CHAT = "12345678-1234-1234-1234-123456789abc"


def send(stream, value):
    data = json.dumps(value).encode()
    stream.write(struct.pack("=I", len(data)) + data)
    stream.flush()


def read(stream):
    header = stream.read(4)
    size = struct.unpack("=I", header)[0]
    return json.loads(stream.read(size))


class LangdockTests(unittest.TestCase):
    def test_native_bridge_status_focus_and_host_removal(self):
        with tempfile.TemporaryDirectory(prefix="ld-", dir="/tmp") as td:
            root = Path(td)
            broker = Broker(root, mock=True)
            broker_thread = threading.Thread(target=broker.serve)
            broker_thread.start()
            for _ in range(100):
                if (root / "discovery.json").exists():
                    break
                time.sleep(0.02)
            read_fd, write_fd = os.pipe()
            input_stream = os.fdopen(read_fd, "rb")
            writer = os.fdopen(write_fd, "wb")
            output_fd, output_write_fd = os.pipe()
            output_stream = os.fdopen(output_fd, "rb")
            output = os.fdopen(output_write_fd, "wb")
            host = NativeHost(input_stream, output, root)
            host_thread = threading.Thread(target=host.run)
            host_thread.start()
            try:
                send(writer, {"type": "status", "chat": CHAT, "state": "busy", "probe": "stop"})
                for _ in range(200):
                    view = broker.registry.view()[0]
                    if view["state"] == "running":
                        break
                    time.sleep(0.02)
                self.assertEqual(view["state"], "running")
                self.assertEqual(view["harness"], "langdock")
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.settimeout(2)
                    client.connect(str(root / "langdock" / f"host-{os.getpid()}.sock"))
                    client.sendall((json.dumps({"chat": CHAT}) + "\n").encode())
                    self.assertFalse(json.loads(client.makefile("rb").readline())["ok"])
                outcome = []
                thread = threading.Thread(target=lambda: outcome.append(broker.handle_press(view)))
                thread.start()
                message = read(output_stream)
                self.assertEqual((message["type"], message["chat"]), ("focus", CHAT))
                send(writer, {"type": "focus-result", "request": message["request"], "ok": True})
                thread.join(5)
                self.assertEqual(outcome[0]["ok"], True)
                send(writer, {"type": "status", "chat": CHAT, "state": "unknown", "probe": "hidden"})
                for _ in range(100):
                    if broker.registry.view()[0]["state"] == "unknown":
                        break
                    time.sleep(0.02)
                self.assertEqual(broker.registry.view()[0]["state"], "unknown")
                send(writer, {"type": "closed", "chat": CHAT})
                for _ in range(100):
                    if broker.registry.view()[0]["id"] is None:
                        break
                    time.sleep(0.02)
                self.assertIsNone(broker.registry.view()[0]["id"])
                self.assertFalse(broker.handle_press(view)["ok"])
                send(writer, {"type": "status", "chat": CHAT, "state": "idle", "probe": "send"})
                for _ in range(100):
                    if broker.registry.view()[0]["state"] == "idle":
                        break
                    time.sleep(0.02)
                self.assertEqual(broker.registry.view()[0]["state"], "idle")
                send(writer, {"type": "status", "chat": CHAT, "state": "unknown", "probe": "closed"})
                for _ in range(100):
                    if broker.registry.view()[0]["id"] is None:
                        break
                    time.sleep(0.02)
                self.assertIsNone(broker.registry.view()[0]["id"])
                self.assertFalse(
                    focus({"process": {"pid": os.getpid()}, "windowToken": "https://evil.test"}, root)["ok"]
                )
            finally:
                writer.close()
                host_thread.join(5)
                input_stream.close()
                output.close()
                output_stream.close()
                broker.stop.set()
                broker_thread.join(5)
            self.assertFalse(host_thread.is_alive())
            self.assertFalse((root / "langdock" / f"host-{os.getpid()}.sock").exists())

    def test_rejects_bad_native_status_without_forwarding(self):
        host = NativeHost(io.BytesIO(), io.BytesIO())
        with patch("ocdeck.langdock.request") as request:
            for chat, state in ((CHAT, "running"), ("https://evil.test/", "busy"), (CHAT.upper(), "idle")):
                with self.subTest(chat=chat, state=state), self.assertRaises(ValueError):
                    host.sync(chat, state, "hidden")
            request.assert_not_called()

    def test_close_cannot_remove_another_producer(self):
        with tempfile.TemporaryDirectory() as td:
            broker = Broker(td, mock=True, probe=lambda _: True)
            host = NativeHost(io.BytesIO(), io.BytesIO(), td)
            key = "langdock-" + CHAT.replace("-", "")
            broker.registry.upsert({"id": key, "process": host.process})
            broker.registry.snapshot(key, {"status": "idle", "producer": "new-host", "seq": 1})
            host.sessions[CHAT] = 1
            with patch(
                "ocdeck.langdock.request",
                side_effect=lambda method, path, body, **_: broker.dispatch(method, path, body),
            ):
                host.remove(CHAT)
            self.assertEqual(broker.registry.view()[0]["id"], key)


if __name__ == "__main__":
    unittest.main()
