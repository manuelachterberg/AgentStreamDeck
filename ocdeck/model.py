"""Serialized registry. Color is a projection; button presses never mutate it."""

import copy
import threading
import time
import uuid
from .security import scrub_text


class Registry:
    def __init__(
        self,
        probe,
        clock=time.monotonic,
        stale_after=10,
        slots=6,
        secrets=(),
        copilot_gray_after=1800,
        copilot_remove_after=7200,
    ):
        self.probe, self.clock, self.stale_after = probe, clock, stale_after
        self.copilot_gray_after = copilot_gray_after
        self.copilot_remove_after = copilot_remove_after
        self.secrets = secrets
        if slots not in (6, 15, 32):
            raise ValueError("slots must be 6, 15 or 32")
        self.lock = threading.RLock()
        self.records = {}
        self.slots: list[str | None] = [None] * slots
        self.generations = [0] * slots
        self.epoch = str(uuid.uuid4())

    def resize(self, count):
        if count not in (6, 15, 32):
            raise ValueError("slots must be 6, 15 or 32")
        with self.lock:
            if count == len(self.slots):
                return
            old_generations = self.generations
            self.slots = [None] * count
            self.generations = [(old_generations[i] if i < len(old_generations) else 0) + 1 for i in range(count)]
            for i, record in enumerate(self.records.values()):
                record["slot"] = i if i < count else None
                if i < count:
                    self.slots[i] = record["id"]

    def upsert(self, data):
        key = data.get("id", "")
        if not isinstance(key, str) or not 1 <= len(key) <= 128:
            raise ValueError("id must be 1..128 characters")
        with self.lock:
            record = self.records.get(key)
            if record is None:
                process = data.get("process")
                if not isinstance(process, dict) or self.probe(process) is not True:
                    raise ValueError("process identity is not live on this host")
                slot = next((i for i, value in enumerate(self.slots) if value is None), None)
                if slot is not None:
                    self.generations[slot] += 1
                    self.slots[slot] = key
                record = {
                    "id": key,
                    "process": process,
                    "slot": slot,
                    "label": scrub_text(str(data.get("label", "OpenCode")), self.secrets)[:100],
                    "harness": scrub_text(str(data.get("harness", "")), self.secrets)[:40],
                    "windowToken": str(data.get("windowToken", ""))[:128],
                    "windowHwnd": int(data.get("windowHwnd", 0) or 0),
                    "windowPid": int(data.get("windowPid", 0) or 0),
                    "eventDriven": bool(data.get("eventDriven", False)),
                    "seq": -1,
                    "producer": None,
                    "retired": [],
                    "status": "unknown",
                    "pending": 0,
                    "lastState": 0,
                    "lastSeen": self.clock(),
                    "detail": "Connecting",
                }
                self.records[key] = record
            elif data.get("process") != record["process"]:
                raise ValueError("instance process identity cannot change")
            if data.get("windowHwnd"):
                record["windowHwnd"] = int(data["windowHwnd"])
            if data.get("windowPid"):
                record["windowPid"] = int(data["windowPid"])
            if data.get("eventDriven"):
                record["eventDriven"] = True
            record["lastSeen"] = self.clock()
            return copy.deepcopy(record)

    def snapshot(self, key, data):
        status = data.get("status")
        if status not in ("idle", "busy", "retry", "unknown"):
            raise ValueError("invalid status")
        seq, producer = data.get("seq"), data.get("producer")
        if not isinstance(seq, int) or seq < 0 or not isinstance(producer, str) or not producer or len(producer) > 128:
            raise ValueError("invalid sequence/producer")
        pending = data.get("pending", 0)
        if type(pending) is not int or not 0 <= pending <= 10000:
            raise ValueError("invalid pending count")
        requests = data.get("requestIds", [])
        if (
            not isinstance(requests, list)
            or len(requests) > 10000
            or any(
                not isinstance(x, str) or len(x) != 64 or any(c not in "0123456789abcdef" for c in x) for x in requests
            )
        ):
            raise ValueError("requestIds must contain SHA256 metadata identities")
        waiting = data.get("inputNeeded", False)
        known = data.get("pendingKnown", True)
        if type(waiting) is not bool or type(known) is not bool:
            raise ValueError("inputNeeded/pendingKnown must be boolean")
        outcome = data.get("outcome")
        outcome_id = data.get("outcomeId")
        if outcome is not None or outcome_id is not None:
            if (
                outcome not in ("success", "failure")
                or not isinstance(outcome_id, str)
                or not 1 <= len(outcome_id) <= 128
            ):
                raise ValueError("outcome requires success/failure and an outcomeId of 1..128 characters")
        with self.lock:
            r = self.records[key]
            if producer in r["retired"]:
                return False
            if r["producer"] != producer:
                if r["producer"]:
                    r["retired"].append(r["producer"])
                r["producer"], r["seq"] = producer, -1
            if seq <= r["seq"]:
                return False
            r.update(
                seq=seq,
                status=status,
                pending=pending,
                inputNeeded=waiting,
                pendingKnown=known,
                requestIds=list(set(requests)),
                detail=scrub_text(str(data.get("detail", "")), self.secrets)[:200],
                lastState=self.clock(),
                lastSeen=self.clock(),
            )
            if outcome is not None:
                r.update(outcome=outcome, outcomeId=outcome_id)
            return True

    def remove(self, key):
        with self.lock:
            r = self.records.pop(key, None)
            if r and r["slot"] is not None:
                slot = r["slot"]
                self.slots[slot] = None
                self.generations[slot] += 1
            # Overflow agents take a freed slot in registration order.
            for candidate in self.records.values():
                if candidate["slot"] is None and None in self.slots:
                    slot = self.slots.index(None)
                    self.generations[slot] += 1
                    self.slots[slot], candidate["slot"] = candidate["id"], slot

    def remove_owned(self, key, process, producer):
        with self.lock:
            record = self.records.get(key)
            if not record or record["process"] != process or record["producer"] != producer:
                return False
            self.remove(key)
            return True

    def sweep(self):
        with self.lock:
            for key, record in list(self.records.items()):
                if self.probe(record["process"]) is False or (
                    record["harness"] == "copilot-vscode"
                    and record["eventDriven"]
                    and self.clock() - record["lastSeen"] >= self.copilot_remove_after
                ):
                    self.remove(key)

    def view(self):
        with self.lock:
            result = []
            for slot, key in enumerate(self.slots):
                r = self.records.get(key)
                state = "off"
                if r:
                    if (
                        r["harness"] == "copilot-vscode"
                        and r["eventDriven"]
                        and self.clock() - r["lastSeen"] >= self.copilot_gray_after
                    ):
                        state = "stale"
                    elif (
                        not r.get("eventDriven")
                        and self.clock() - r["lastState"] > self.stale_after
                        or r["status"] == "unknown"
                    ):
                        state = "unknown"
                    elif r["pending"] or r.get("inputNeeded"):
                        state = "input"
                    elif r["status"] in ("busy", "retry"):
                        state = "running"
                    else:
                        state = "idle"
                result.append(
                    {
                        "slot": slot,
                        "generation": self.generations[slot],
                        "id": key,
                        "state": state,
                        "label": r["label"] if r else "",
                        "detail": r["detail"] if r else "",
                        "harness": r["harness"] if r else "",
                        "pending": r["pending"] if r and r.get("pendingKnown", True) else None,
                        "requestIds": r.get("requestIds", []) if r else [],
                        "outcome": r.get("outcome") if r else None,
                        "outcomeId": r.get("outcomeId") if r else None,
                    }
                )
            return result

    def resolve(self, slot, generation, key):
        with self.lock:
            if type(slot) is not int or not 0 <= slot < len(self.slots):
                return None
            if self.slots[slot] != key or self.generations[slot] != generation:
                return None
            r = self.records.get(key)
            if not r or self.probe(r["process"]) is not True:
                return None
            return copy.deepcopy(r)
