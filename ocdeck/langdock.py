"""Local native-messaging bridge for the Langdock browser extension."""

import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import struct
import sys
import threading

from .common import atomic_json, home, identity, request

HOST = "com.agentstreamdeck.langdock"
EXTENSION_ID = "loghegkicpoenfankemeknkmlcopblid"
ORIGIN = f"chrome-extension://{EXTENSION_ID}/"
CHAT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
MAX_MESSAGE = 65536


def socket_path(root, pid):
    return Path(root) / "langdock" / f"host-{int(pid)}.sock"


def install():
    if sys.platform != "darwin":
        raise RuntimeError("Langdock native messaging installation currently supports macOS only")
    from .harness import SOURCE

    extension = SOURCE / "plugins" / "langdock"
    if not (extension / "manifest.json").is_file():
        raise RuntimeError("Langdock extension assets are missing")
    directory = home() / "langdock"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    wrapper = directory / "native-host"
    content = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -m ocdeck.langdock "$@"\n'
    if wrapper.exists() and wrapper.read_text() != content:
        raise RuntimeError(f"Existing native host differs; inspect it before replacing: {wrapper}")
    wrapper.write_text(content)
    wrapper.chmod(0o700)
    manifest_path = Path.home() / "Library/Application Support/Vivaldi/NativeMessagingHosts" / f"{HOST}.json"
    manifest = {
        "name": HOST,
        "description": "AgentStreamDeck Langdock bridge",
        "path": str(wrapper),
        "type": "stdio",
        "allowed_origins": [ORIGIN],
    }
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text())
        if previous != manifest:
            raise RuntimeError(f"Existing native host manifest differs; inspect it before replacing: {manifest_path}")
    atomic_json(manifest_path, manifest)
    return extension


def focus(record, root):
    token = record.get("windowToken", "")
    chat = token.removeprefix("langdock:")
    process = record.get("process", {})
    if not token.startswith("langdock:") or not CHAT.fullmatch(chat) or type(process.get("pid")) is not int:
        return {"ok": False, "reason": "Invalid Langdock session mapping"}
    try:
        token = (Path(root) / "token").read_text(encoding="ascii").strip()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(5)
            conn.connect(str(socket_path(root, process["pid"])))
            conn.sendall((json.dumps({"chat": chat, "token": token}) + "\n").encode())
            reply = conn.makefile("rb").readline(MAX_MESSAGE + 1)
            result = json.loads(reply)
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise ValueError("Invalid Langdock focus response")
        return result
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return {"ok": False, "reason": f"Langdock bridge unavailable: {exc}"}


class NativeHost:
    def __init__(self, source, sink, root=None):
        self.source, self.sink = source, sink
        self.root = Path(root or home())
        self.process = identity()
        self.producer = "langdock-" + secrets.token_hex(16)
        self.sessions = {}
        self.pending = {}
        self.lock = threading.Lock()
        self.output_lock = threading.Lock()
        self.stop = threading.Event()

    def send(self, value):
        raw = json.dumps(value, separators=(",", ":")).encode()
        if len(raw) > MAX_MESSAGE:
            raise ValueError("Native message too large")
        with self.output_lock:
            self.sink.write(struct.pack("=I", len(raw)) + raw)
            self.sink.flush()

    def sync(self, chat, state, probe):
        if not isinstance(chat, str) or not CHAT.fullmatch(chat) or state not in ("busy", "idle", "unknown"):
            raise ValueError("Invalid Langdock status")
        if probe not in ("hidden", "no-controls", "stop", "send", "closed"):
            raise ValueError("Invalid Langdock status diagnostic")
        if probe == "closed":
            self.remove(chat)
            return
        key = "langdock-" + chat.replace("-", "")
        request(
            "POST",
            "/v1/register",
            {
                "id": key,
                "process": self.process,
                "label": "Langdock:" + chat[:8],
                "harness": "langdock",
                "windowToken": "langdock:" + chat,
            },
            root=self.root,
        )
        with self.lock:
            sequence = self.sessions.get(chat, 0) + 1
            self.sessions[chat] = sequence
        result = request(
            "PUT",
            "/v1/instances/" + key,
            {"status": state, "pending": 0, "producer": self.producer, "seq": sequence, "detail": probe},
            root=self.root,
        )
        if not result.get("accepted"):
            raise RuntimeError("Broker rejected Langdock status")

    def remove(self, chat):
        if not isinstance(chat, str) or not CHAT.fullmatch(chat):
            raise ValueError("Invalid Langdock chat identifier")
        with self.lock:
            if chat not in self.sessions:
                return
        key = "langdock-" + chat.replace("-", "")
        request(
            "DELETE",
            "/v1/instances/" + key,
            {"process": self.process, "producer": self.producer},
            root=self.root,
        )
        with self.lock:
            self.sessions.pop(chat, None)

    def receive(self, message):
        if not isinstance(message, dict):
            raise ValueError("Native message must be an object")
        if message.get("type") == "status":
            self.sync(message.get("chat"), message.get("state"), message.get("probe"))
        elif message.get("type") == "closed":
            self.remove(message.get("chat"))
        elif message.get("type") == "focus-result":
            key, ok = message.get("request"), message.get("ok")
            if not isinstance(key, str) or type(ok) is not bool:
                raise ValueError("Invalid Langdock focus result")
            with self.lock:
                waiting = self.pending.get(key)
                if waiting:
                    waiting["ok"] = ok
                    waiting["event"].set()
        else:
            raise ValueError("Unknown Langdock native message")

    def handle_focus(self, conn):
        with conn:
            conn.settimeout(1)
            try:
                data = json.loads(conn.makefile("rb").readline(MAX_MESSAGE + 1))
                chat = data.get("chat") if isinstance(data, dict) else None
                token = data.get("token") if isinstance(data, dict) else None
                expected = (self.root / "token").read_text(encoding="ascii").strip()
                if not isinstance(token, str) or not hmac.compare_digest(token, expected):
                    raise ValueError("Unauthorized Langdock focus request")
                if not isinstance(chat, str) or not CHAT.fullmatch(chat):
                    raise ValueError("Invalid Langdock chat identifier")
                with self.lock:
                    if chat not in self.sessions:
                        raise ValueError("Langdock chat is not registered by this bridge")
                    key = secrets.token_hex(16)
                    waiting = {"event": threading.Event(), "ok": False}
                    self.pending[key] = waiting
                try:
                    self.send({"type": "focus", "chat": chat, "request": key})
                    if not waiting["event"].wait(3):
                        raise TimeoutError("Langdock browser did not confirm focus")
                    result = {"ok": waiting["ok"]}
                    if not result["ok"]:
                        result["reason"] = "Langdock tab not uniquely found or browser focus not confirmed"
                finally:
                    with self.lock:
                        self.pending.pop(key, None)
            except (OSError, ValueError, TimeoutError) as exc:
                result = {"ok": False, "reason": str(exc)}
            try:
                conn.sendall((json.dumps(result) + "\n").encode())
            except OSError as exc:
                print(f"AgentStreamDeck Langdock focus response failed: {exc}", file=sys.stderr)

    def listen(self, server):
        while not self.stop.is_set():
            try:
                conn, _ = server.accept()
            except socket.timeout:
                continue
            except OSError:
                if not self.stop.is_set():
                    raise
                return
            self.handle_focus(conn)

    def run(self):
        path = socket_path(self.root, self.process["pid"])
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        path.chmod(0o600)
        server.listen(4)
        server.settimeout(0.5)
        thread = threading.Thread(target=self.listen, args=(server,), daemon=True)
        thread.start()
        try:
            while True:
                header = self.source.read(4)
                if not header:
                    break
                if len(header) != 4:
                    raise ValueError("Incomplete native message header")
                size = struct.unpack("=I", header)[0]
                if size > MAX_MESSAGE:
                    raise ValueError("Native message too large")
                raw = self.source.read(size)
                if len(raw) != size:
                    raise ValueError("Incomplete native message")
                try:
                    self.receive(json.loads(raw))
                except (OSError, ValueError, RuntimeError) as exc:
                    print(f"AgentStreamDeck Langdock bridge: {exc}", file=sys.stderr)
                    self.send({"type": "error", "message": "Langdock bridge failed; inspect native host logs"})
        finally:
            self.stop.set()
            server.close()
            thread.join(1)
            path.unlink(missing_ok=True)


def main():
    if len(sys.argv) != 2 or sys.argv[1] != ORIGIN:
        print("AgentStreamDeck Langdock bridge: unapproved extension origin", file=sys.stderr)
        return 1
    try:
        NativeHost(sys.stdin.buffer, sys.stdout.buffer).run()
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"AgentStreamDeck Langdock bridge: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
