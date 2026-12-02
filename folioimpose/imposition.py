"""Planning for nested, single-fold signatures with millimetre trim geometry."""

from dataclasses import asdict, dataclass, field, replace

from .creep import (
    Creep,
    CreepConfig,
    CreepParameters,
    CreepPolicy,
    CreepSettings,
    compensation_for_layer,
    creep_amount,
    creep_compensation,
    creep_offset,
    sheet_layer_index,
)
from .manuscript import Page, dimension, identifier

# Re-exported for callers that import the creep API from the imposition module.
__all__ = [
    "Stock", "Rect", "Slot", "Placement", "Sheet", "Signature",
    "CreepSettings", "CreepConfig", "CreepParameters", "CreepPolicy", "Creep",
    "creep_compensation", "creep_offset", "creep_amount",
    "compensation_for_layer", "sheet_layer_index",
    "validate_capacity", "plan", "impose_signature", "build_side",
    "trim_rect", "compensate_trim_rect", "trim_fits", "trim_violations",
    "TrimViolation", "placement_violation_message",
    "placement_record",
]


@dataclass(frozen=True)
class Stock:
    name: str
    width: int
    height: int
    margin: int
    turn: str

    @classmethod
    def read(cls, record):
        stock = cls(
            identifier(record["name"], "stock name"),
            dimension(record["width"], "Stock width"),
            dimension(record["height"], "Stock height"),
            dimension(record["margin"], "Stock edge allowance"),
            record["turn"],
        )
        if stock.turn not in ("long", "short"):
            raise ValueError("Sheet turnover must be long or short")
        if 2 * stock.margin >= min(stock.width, stock.height):
            raise ValueError("Allowance leaves no printable area")
        return stock


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: int
    height: int


@dataclass(frozen=True)
class Slot:
    binding: int
    number: int
    page: Page | None


@dataclass(frozen=True)
class Placement:
    panel: str
    slot: Slot
    trim: Rect | None
    rotation: int
    creep: float = 0.0


@dataclass(frozen=True)
class Sheet:
    number: int
    front: tuple[Placement, ...]
    back: tuple[Placement, ...]


@dataclass(frozen=True)
class Signature:
    number: int
    first: int
    capacity: int
    stock: Stock
    slots: tuple[Slot, ...]
    sheets: tuple[Sheet, ...]
    creep: CreepSettings = field(default_factory=CreepSettings)

    def creep_applied(self):
        """True when a real page 版心 (trim rectangle) actually moved."""
        return any(
            placement.creep != 0.0 and placement.trim is not None
            for sheet in self.sheets
            for side in ("front", "back")
            for placement in getattr(sheet, side)
        )

    def snapshot(self):
        snapshot = {
            "number": self.number, "first": self.first, "capacity": self.capacity,
            "stock": asdict(self.stock),
            "pages": [slot.page.record() for slot in self.slots if slot.page is not None],
            "sheets": [
                {"number": sheet.number, "front": [placement_record(p) for p in sheet.front],
                 "back": [placement_record(p) for p in sheet.back]}
                for sheet in self.sheets
            ],
        }
        # Only record the creep provenance when it actually displaced artwork;
        # an uncompensated signature keeps the exact V1 snapshot shape.
        if self.creep is not None and self.creep.active and self.creep_applied():
            snapshot["creep"] = self.creep.record()
        return snapshot


def placement_record(placement):
    slot = placement.slot
    record = {
        "panel": placement.panel, "binding": slot.binding,
        "logical_page": slot.number if slot.page is not None else None,
        "page_id": slot.page.id if slot.page is not None else None,
        "revision": slot.page.revision if slot.page is not None else None,
        "trim": asdict(placement.trim) if placement.trim is not None else None,
        "rotation": placement.rotation,
    }
    # Omit zero shift and padding-only layer metadata so historical (V1)
    # placement records stay canonical and only displaced 版心 carry it.
    if placement.creep != 0.0 and placement.trim is not None:
        record["creep"] = placement.creep
    return record


def validate_capacity(capacity):
    if type(capacity) is not int or capacity not in (4, 8, 12, 16):
        raise ValueError("Signature capacity must be 4, 8, 12 or 16")
    return capacity


def plan(pages, stock, capacity, creep=None):
    validate_capacity(capacity)
    settings = creep if isinstance(creep, CreepSettings) else CreepSettings.read(creep)
    return tuple(
        impose_signature(
            index // capacity + 1, index + 1, pages[index:index + capacity],
            stock, capacity, settings,
        )
        for index in range(0, len(pages), capacity)
    )


def impose_signature(number, first, pages, stock, capacity, creep=None):
    settings = creep if isinstance(creep, CreepSettings) else CreepSettings.read(creep)
    slots = tuple(
        Slot(index + 1, first + index, pages[index] if index < len(pages) else None)
        for index in range(capacity)
    )
    sheets = []
    for layer in range(capacity // 4):
        # layer 0 is the outermost sheet and receives no compensation; each
        # deeper nested layer shifts further toward the spine.
        delta = settings.offset(layer)
        low, high = 2 * layer, capacity - 1 - 2 * layer
        front = build_side((slots[high], slots[low]), stock, rotation=0, delta=delta)
        back_slots = (slots[low + 1], slots[high - 1])
        rotation = 0
        if stock.turn == "short":
            back_slots = back_slots[::-1]
            rotation = 180
        # The same delta is used for front and back of this physical sheet so
        # the two sides of one leaf align after folding.
        sheets.append(Sheet(layer + 1, front, build_side(back_slots, stock, rotation, delta)))
    return Signature(number, first, capacity, stock, slots, tuple(sheets), settings)


def build_side(slots, stock, rotation, delta=0.0):
    return tuple(
        Placement(
            panel, slot,
            compensate_trim_rect(trim_rect(panel, slot.page, stock), panel, delta),
            rotation, delta,
        )
        for panel, slot in zip(("left", "right"), slots)
    )


def trim_rect(panel, page, stock):
    if page is None:
        return None
    fold = stock.width / 2
    if panel == "left":
        center = (stock.margin + fold) / 2
    else:
        center = (fold + stock.width - stock.margin) / 2
    return Rect(center - page.width / 2, (stock.height - page.height) / 2, page.width, page.height)


def compensate_trim_rect(rect, panel, delta):
    """Shift a trim rectangle ``delta`` mm toward the fold (the spine)."""
    if rect is None or delta == 0:
        return rect
    if panel == "left":
        # Left panel's fold edge is its right side: move right.
        return replace(rect, x=round(rect.x + delta, 3))
    # Right panel's fold edge is its left side: move left.
    return replace(rect, x=round(rect.x - delta, 3))


@dataclass(frozen=True)
class TrimViolation:
    """A trim rectangle crossing one of the face's limits."""

    boundary: str  # "fold" (本面折线) or "printable" (可印边界)
    edge: str      # "spine", "outer", "top" or "bottom"
    overshoot: float  # mm beyond the limit
    limit: float
    actual: float


def trim_violations(placement, stock):
    """Return every fold/printable-boundary crossing of a placement's trim."""
    rect = placement.trim
    if rect is None:
        return ()
    fold = stock.width / 2
    found = []
    if placement.panel == "left":
        spine_edge = rect.x + rect.width
        if spine_edge > fold:
            found.append(TrimViolation("fold", "spine", round(spine_edge - fold, 3), fold,
                                       round(spine_edge, 3)))
        outer_edge = rect.x
        if outer_edge < stock.margin:
            found.append(TrimViolation("printable", "outer",
                                       round(stock.margin - outer_edge, 3), stock.margin,
                                       round(outer_edge, 3)))
    else:
        spine_edge = rect.x
        if spine_edge < fold:
            found.append(TrimViolation("fold", "spine", round(fold - spine_edge, 3), fold,
                                       round(spine_edge, 3)))
        outer_edge = rect.x + rect.width
        outer_limit = stock.width - stock.margin
        if outer_edge > outer_limit:
            found.append(TrimViolation("printable", "outer",
                                       round(outer_edge - outer_limit, 3), outer_limit,
                                       round(outer_edge, 3)))
    if rect.y < stock.margin:
        found.append(TrimViolation("printable", "top", round(stock.margin - rect.y, 3),
                                   stock.margin, round(rect.y, 3)))
    bottom_edge = rect.y + rect.height
    bottom_limit = stock.height - stock.margin
    if bottom_edge > bottom_limit:
        found.append(TrimViolation("printable", "bottom",
                                   round(bottom_edge - bottom_limit, 3), bottom_limit,
                                   round(bottom_edge, 3)))
    return tuple(found)


def trim_fits(placement, stock):
    return not trim_violations(placement, stock)


def format_trim_violation(violation):
    if violation.boundary == "fold":
        return (f"spine edge {violation.actual:g} mm crosses the fold line at "
                f"{violation.limit:g} mm (overshoot {violation.overshoot:g} mm)")
    edge_label = {"outer": "outer", "top": "top", "bottom": "bottom"}[violation.edge]
    return (f"{edge_label} edge {violation.actual:g} mm crosses the printable boundary at "
            f"{violation.limit:g} mm (overshoot {violation.overshoot:g} mm)")


def placement_violation_message(placement, sheet_number, side, stock):
    """Human-readable, machine-greppable finding for one plate position."""
    violations = trim_violations(placement, stock)
    if not violations:
        return None
    location = f"Sheet {sheet_number} {side} {placement.panel}"
    page = placement.slot.number
    if placement.creep == 0.0:
        # Preserve the established preflight wording for ordinary overflow.
        return f"{location}: page {page} trim exceeds the printable panel"
    details = "; ".join(format_trim_violation(item) for item in violations)
    return (f"{location}: page {page} trim after creep compensation of "
            f"{placement.creep:g} mm toward the spine exceeds the boundary: {details}")
