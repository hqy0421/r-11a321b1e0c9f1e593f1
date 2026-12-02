"""Layer-index creep (爬移) compensation for nested thick-paper signatures.

When several single-fold sheets are nested (套帖), the thicker the stock the
more the inner sheets creep out at the fore-edge after folding.  The press
compensates by moving every inner sheet's imposed artwork toward the spine
(the fold line) before printing.

The compensation is a linear function of the paper caliper and the sheet's
0-based layer index counted from the outside::

    delta(layer) = layer * paper_thickness * device_factor

Layer ``0`` is the outermost sheet (``Sheet.number == 1``) and therefore keeps
its original coordinates.  The same delta is applied to both sides of one
physical sheet, so the front and back leaves line up after folding.

The device factor is an independently adjustable calibration parameter of the
folding/finishing device; ``paper_thickness`` is the stock caliper.  Both are
kept in :class:`CreepSettings` so a signed proof can embed the exact parameters
that produced its coordinates and restore them verbatim from history.
"""

from dataclasses import dataclass
import math

MM = "mm"


def _non_negative_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number in millimetres")
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{label} must be a finite non-negative number")
    return number


def creep_compensation(layer_index, paper_thickness, factor=1.0):
    """Return the spine-ward shift in mm for one sheet layer.

    ``layer_index`` is 0 for the outermost sheet, 1 for the first nested
    sheet, and so on.  ``paper_thickness`` is the stock caliper in mm and
    ``factor`` the device calibration coefficient (default 1.0).

    The two numeric inputs are interpreted by role: the non-negative integer
    argument is the layer index, so ``creep_compensation(1, 0.1)`` and
    ``creep_compensation(0.1, 1)`` both yield 0.1 mm.
    """
    a, b = layer_index, paper_thickness
    a_is_layer = type(a) is int and a >= 0
    b_is_layer = type(b) is int and b >= 0
    if a_is_layer:
        layer, thickness = a, b
    elif b_is_layer:
        layer, thickness = b, a
    else:
        raise ValueError("Creep layer index must be a non-negative integer (0 = outermost sheet)")
    thickness = _non_negative_number(thickness, "Paper thickness")
    device_factor = _non_negative_number(factor, "Device creep factor")
    return round(layer * thickness * device_factor, 6)


# Descriptive aliases for the same canonical calculation.
creep_offset = creep_compensation
creep_amount = creep_compensation
compensation_for_layer = creep_compensation
layer_creep = creep_compensation


def sheet_layer_index(sheet_number):
    """0-based outer-to-inner layer index for a 1-based ``Sheet.number``."""
    if type(sheet_number) is not int or sheet_number < 1:
        raise ValueError("Sheet number must be a positive integer")
    return sheet_number - 1


@dataclass(frozen=True, init=False)
class CreepSettings:
    """Adjustable paper/device creep parameters.

    The two parameters are independent: ``paper_thickness`` is the stock
    caliper while ``factor`` is the device's own creep calibration.  A
    thickness (or factor) of zero disables compensation entirely.
    """

    paper_thickness: float = 0.0
    factor: float = 1.0

    def __init__(self, paper_thickness=0.0, factor=1.0, *, thickness=None,
                 creep_factor=None, device_factor=None, coefficient=None):
        thickness_value = paper_thickness if thickness is None else thickness
        factor_value = factor
        for alias in (creep_factor, device_factor, coefficient):
            if alias is not None:
                factor_value = alias
        thickness_value = _non_negative_number(thickness_value, "Paper thickness")
        factor_value = _non_negative_number(factor_value, "Device creep factor")
        object.__setattr__(self, "paper_thickness", thickness_value)
        object.__setattr__(self, "factor", factor_value)

    @classmethod
    def read(cls, record):
        """Read settings from a project/snapshot record (missing -> disabled)."""
        if record is None:
            return cls()
        if isinstance(record, cls):
            return record
        if not isinstance(record, dict):
            raise ValueError("Invalid creep parameters")
        thickness = record.get(
            "paper_thickness",
            record.get("paper_thickness_mm",
                       record.get("thickness_mm",
                                  record.get("thickness",
                                             record.get("paper_caliper", 0.0)))),
        )
        factor = record.get(
            "factor",
            record.get("creep_factor",
                       record.get("device_factor",
                                  record.get("coefficient",
                                             record.get("ratio",
                                                        record.get("multiplier", 1.0))))),
        )
        return cls(thickness, factor)

    def record(self):
        return {"paper_thickness": self.paper_thickness, "factor": self.factor}

    @property
    def thickness(self):
        """Alias for :attr:`paper_thickness`."""
        return self.paper_thickness

    @property
    def creep_factor(self):
        """Alias for :attr:`factor`."""
        return self.factor

    @property
    def active(self):
        """True when the parameters can move at least one nested layer."""
        return self.paper_thickness > 0 and self.factor > 0

    def offset(self, layer_index):
        """Compensation (mm) for the given 0-based layer index."""
        return creep_compensation(layer_index, self.paper_thickness, self.factor)

    def offset_for_sheet(self, sheet_number):
        """Compensation (mm) for a 1-based :class:`~folioimpose.imposition.Sheet`."""
        return self.offset(sheet_layer_index(sheet_number))

    def __str__(self):
        if not self.active:
            return "Creep compensation off"
        return f"Creep {self.paper_thickness:g} mm/layer x device {self.factor:g}"


# Conventional aliases used by callers that name the configuration differently.
CreepConfig = CreepSettings
CreepParameters = CreepSettings
CreepPolicy = CreepSettings
Creep = CreepSettings
