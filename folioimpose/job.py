"""Project state, current proofs and V1 workbench persistence."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import tempfile

from .creep import CreepSettings
from .imposition import (
    Stock,
    plan,
    placement_violation_message,
)
from .manuscript import identifier, read_pages, substitute
from .proofs import Approval, current_approval, fingerprint


def atomic_write(path, payload):
    path = Path(path)
    pending = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            pending = Path(stream.name)
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        pending.replace(path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


class Job:
    def __init__(self, name, pages, stock, capacity, history=(), active=(), creep=None):
        self.name = identifier(name, "job name")
        self.pages, self.stock, self.capacity = pages, stock, capacity
        self.creep = CreepSettings.read(creep)
        self.layout = plan(pages, stock, capacity, self.creep)
        self.history = tuple(history)
        self.active = frozenset(active)
        evidence = {approval.digest for approval in self.history}
        available = {fingerprint(signature) for signature in self.layout}
        if not self.active <= evidence & available:
            raise ValueError("Active approvals must match the current layout and its history")

    @classmethod
    def read(cls, path):
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        if type(data["format"]) is not int or data["format"] != 1:
            raise ValueError("Unsupported FolioImpose project format")
        stock_record = data["stock"]
        creep_record = (
            data.get("creep")
            if data.get("creep") is not None
            else data.get("creep_settings", data.get("creep_config"))
        )
        if creep_record is None and isinstance(stock_record, dict):
            # Tolerate projects that folded the paper caliper / device factor
            # into the stock record.
            stock_creep_keys = (
                "paper_thickness", "paper_thickness_mm", "thickness_mm",
                "thickness", "paper_caliper",
                "factor", "creep_factor", "device_factor", "coefficient",
                "ratio", "multiplier",
            )
            nested = {key: stock_record[key] for key in stock_creep_keys if key in stock_record}
            if nested:
                creep_record = nested
        return cls(
            data["name"], read_pages(data["pages"]), Stock.read(stock_record),
            data["capacity"], (Approval.read(item) for item in data["history"]), data["active"],
            CreepSettings.read(creep_record),
        )

    def record(self):
        return {
            "format": 1, "name": self.name, "pages": [page.record() for page in self.pages],
            "stock": asdict(self.stock), "capacity": self.capacity,
            "creep": self.creep.record(),
            "history": [approval.record() for approval in self.history], "active": sorted(self.active),
        }

    def save(self, path):
        atomic_write(path, (json.dumps(self.record(), ensure_ascii=False, indent=2) + "\n").encode("utf-8"))

    def replan(self, pages, stock, capacity, creep=None):
        if creep is not None:
            self.creep = CreepSettings.read(creep)
        layout = plan(pages, stock, capacity, self.creep)
        # Approval digests cover the exact signed coordinates (including creep
        # shifts); signatures whose 版心 did not move keep their approval.
        active = self.active & {fingerprint(signature) for signature in layout}
        self.pages, self.stock, self.capacity, self.layout, self.active = pages, stock, capacity, layout, active

    def replace_page(self, target, replacement):
        self.replan(substitute(self.pages, target, replacement), self.stock, self.capacity)

    def configure(self, stock, capacity, creep=None):
        self.replan(self.pages, stock, capacity, creep)

    def set_creep(self, creep):
        """Adjust the device/paper creep parameters and re-impose."""
        self.replan(self.pages, self.stock, self.capacity, creep)

    def sign(self, number, signer):
        if not 1 <= number <= len(self.layout):
            raise ValueError("Unknown signature number")
        signature = self.layout[number - 1]
        violations = []
        for sheet in signature.sheets:
            for side in ("front", "back"):
                for placement in getattr(sheet, side):
                    message = placement_violation_message(
                        placement, sheet.number, side, signature.stock
                    )
                    if message is not None:
                        violations.append(message)
        if violations:
            raise ValueError(
                f"Cannot sign signature {signature.number}; resolve fold/printable "
                f"violations first: " + " | ".join(violations)
            )
        approval = Approval.sign(signature, signer)
        self.history += (approval,)
        self.active |= {approval.digest}
        return approval

    def approval_for(self, signature):
        if fingerprint(signature) in self.active:
            return current_approval(signature, self.history)
        return None
