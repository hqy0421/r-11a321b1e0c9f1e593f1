"""Creep (爬移) compensation: layer shifts, blocking, re-sign and history."""

import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from folioimpose import (
    CreepConfig,
    CreepSettings,
    creep_compensation,
)
from folioimpose.creep import CreepParameters, Creep
from folioimpose.imposition import (
    Stock,
    plan,
    trim_violations,
)
from folioimpose.job import Job
from folioimpose.output import export_job, preflight
from folioimpose.proofs import fingerprint

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def read_sample(name):
    return Job.read(SAMPLES / name)


def shift_of(placement):
    """Signed x displacement of a placement relative to its unshifted self."""
    return placement.creep


class CreepFormulaTests(unittest.TestCase):
    def test_outer_layer_has_zero_compensation(self):
        self.assertEqual(creep_compensation(0, 0.12), 0.0)
        self.assertEqual(CreepSettings(0.12, 1.0).offset(0), 0.0)
        self.assertEqual(CreepSettings(0.12, 1.0).offset_for_sheet(1), 0.0)

    def test_compensation_is_layer_times_thickness_times_factor(self):
        self.assertEqual(creep_compensation(1, 0.1), 0.1)
        self.assertEqual(creep_compensation(2, 0.1), 0.2)
        self.assertEqual(creep_compensation(1, 0.2, 1.5), 0.3)
        self.assertEqual(creep_compensation(2, 0.2, 1.5), 0.6)
        settings = CreepSettings(paper_thickness=0.2, factor=1.5)
        self.assertEqual(settings.offset(3), 0.9)
        # Argument order is tolerated because the layer is the integer role.
        self.assertEqual(creep_compensation(0.1, 1), 0.1)

    def test_zero_parameters_disable_creep(self):
        self.assertFalse(CreepSettings(0.0, 1.0).active)
        self.assertFalse(CreepSettings(0.1, 0.0).active)
        self.assertEqual(CreepSettings(0.0).offset(4), 0.0)

    def test_invalid_parameters_are_rejected(self):
        with self.assertRaises(ValueError):
            CreepSettings(-0.1, 1.0)
        with self.assertRaises(ValueError):
            CreepSettings(0.1, -1.0)
        with self.assertRaises(ValueError):
            creep_compensation(1.5, 0.1)
        with self.assertRaises(ValueError):
            CreepSettings.read({"paper_thickness": "thick"})

    def test_settings_records_accept_aliases_and_round_trip(self):
        settings = CreepSettings.read({"thickness": 0.15, "device_factor": 2.0})
        self.assertEqual(settings.paper_thickness, 0.15)
        self.assertEqual(settings.factor, 2.0)
        self.assertEqual(settings.thickness, 0.15)
        self.assertEqual(settings.creep_factor, 2.0)
        self.assertEqual(settings.record(), {"paper_thickness": 0.15, "factor": 2.0})
        self.assertEqual(CreepSettings.read(None), CreepSettings())
        self.assertIs(CreepConfig, CreepSettings)
        self.assertIs(CreepParameters, CreepSettings)
        self.assertIs(Creep, CreepSettings)
        # Keyword aliases in the constructor.
        self.assertEqual(CreepSettings(thickness=0.25).paper_thickness, 0.25)
        self.assertEqual(CreepSettings(0.1, creep_factor=3.0).factor, 3.0)


class CreepGeometryTests(unittest.TestCase):
    def setUp(self):
        self.job = read_sample("field-notes.json")
        self.stock = self.job.stock
        self.pages = self.job.pages

    def test_outer_sheet_keeps_original_coordinates(self):
        self.job.set_creep(CreepSettings(0.1, 1.0))
        outer = self.job.layout[0].sheets[0]
        expected = {
            ("front", "left"): (44.75, 50.5),
            ("front", "right"): (245.25, 50.5),
            ("back", "left"): (44.75, 50.5),
            ("back", "right"): (245.25, 50.5),
        }
        for side in ("front", "back"):
            for placement in getattr(outer, side):
                x, y = expected[(side, placement.panel)]
                self.assertEqual((placement.trim.x, placement.trim.y), (x, y))
                self.assertEqual(placement.creep, 0.0)

    def test_inner_sheet_shifts_toward_spine_on_both_panels_and_sides(self):
        self.job.set_creep(CreepSettings(0.1, 1.0))
        inner = self.job.layout[0].sheets[1]
        # Left panel moves right (+x toward fold 212.5); right moves left (-x).
        expected = {
            ("front", "left", 6): 44.85,
            ("front", "right", 3): 245.15,
            ("back", "left", 4): 44.85,
            ("back", "right", 5): 245.15,
        }
        for side in ("front", "back"):
            for placement in getattr(inner, side):
                self.assertAlmostEqual(
                    placement.trim.x, expected[(side, placement.panel, placement.slot.number)]
                )
                self.assertEqual(placement.trim.y, 50.5)
                self.assertEqual(placement.creep, 0.1)

    def test_front_and_back_of_one_sheet_receive_identical_compensation(self):
        creep = CreepSettings(0.12, 1.0)
        self.job.set_creep(creep)
        for signature in self.job.layout:
            for sheet in signature.sheets:
                deltas = {p.creep for side in ("front", "back") for p in getattr(sheet, side)}
                self.assertEqual(len(deltas), 1)
                self.assertEqual(next(iter(deltas)), creep.offset(sheet.number - 1))

    def test_layer_index_scales_with_capacity_sixteen(self):
        creep = CreepSettings(0.2, 1.5)  # delta per layer = 0.3
        layout = plan(self.pages, self.stock, 16, creep)
        self.assertEqual(len(layout), 1)
        signature = layout[0]
        self.assertEqual([s.number for s in signature.sheets], [1, 2, 3, 4])
        for sheet in signature.sheets:
            expected_delta = round((sheet.number - 1) * 0.3, 6)
            for side in ("front", "back"):
                for placement in getattr(sheet, side):
                    self.assertEqual(placement.creep, expected_delta)
        sheet3 = signature.sheets[2]  # layer index 2 -> 0.6 mm
        p05 = sheet3.front[1]        # right panel, logical page 5
        p06 = sheet3.back[0]        # left panel, logical page 6
        self.assertEqual(p05.slot.number, 5)
        self.assertEqual(p06.slot.number, 6)
        self.assertAlmostEqual(p05.trim.x, 245.25 - 0.6)
        self.assertAlmostEqual(p06.trim.x, 44.75 + 0.6)

    def test_short_turn_keeps_spine_ward_direction_and_rotation(self):
        stock = Stock("Mill B", 425, 301, 12, "short")
        self.job.configure(stock, 8, CreepSettings(0.1, 1.0))
        inner = self.job.layout[0].sheets[1]
        rotations = [p.rotation for p in (*inner.front, *inner.back)]
        self.assertEqual(rotations, [0, 0, 180, 180])
        # Panels are still media left/right; shifts point at the centre fold.
        self.assertAlmostEqual(inner.front[0].trim.x, 44.85)   # left -> right
        self.assertAlmostEqual(inner.front[1].trim.x, 245.15)  # right -> left
        self.assertAlmostEqual(inner.back[0].trim.x, 44.85)
        self.assertAlmostEqual(inner.back[1].trim.x, 245.15)

    def test_displacement_is_only_on_real_page_rects(self):
        # Two pages land entirely on the outer sheet of an 8-page signature;
        # the nested sheets are padding-only and must not move 版心.
        job = Job("Two pages", self.pages[:2], self.stock, 8, creep=CreepSettings(1.0, 1.0))
        signature = job.layout[0]
        self.assertFalse(signature.creep_applied())
        self.assertNotIn("creep", signature.snapshot())
        for sheet in signature.sheets:
            for side in ("front", "back"):
                for placement in getattr(sheet, side):
                    if placement.trim is not None:
                        self.assertEqual(placement.creep, 0.0 if sheet.number == 1 else 1.0)
                        # Outer sheet is the only one carrying the two pages.
                    else:
                        self.assertIsNone(placement.trim)


class CreepBlockingTests(unittest.TestCase):
    def setUp(self):
        self.job = read_sample("field-notes.json")
        # 40 mm/layer pushes the layer-1 trim 40 mm toward the fold; the
        # right-panel page 3 spine edge starts 32.75 mm from the fold.
        self.job.set_creep(CreepSettings(40.0, 1.0))

    def test_fold_crossing_names_signature_sheet_and_plate_position(self):
        findings = preflight(self.job)
        fold_findings = [f for f in findings if f.boundary == "fold"]
        target = next(
            f for f in fold_findings
            if f.signature == 1 and f.sheet == 2 and f.side == "front" and f.panel == "right"
        )
        self.assertIn("Sheet 2 front right", target.message)
        self.assertIn("page 3", target.message)
        self.assertIn("fold", target.message.lower())
        self.assertIn("creep", target.message.lower())
        # Signature 2's inner-sheet page 11 is reported at its plate too.
        tail = next(
            f for f in fold_findings
            if f.signature == 2 and f.sheet == 2 and f.side == "front" and f.panel == "right"
        )
        self.assertIn("page 11", tail.message)

    def test_signature_signing_is_blocked_by_creep_overflow(self):
        with self.assertRaisesRegex(ValueError, "fold"):
            self.job.sign(1, "Proofreader")
        # No approval was recorded for the blocked signature.
        self.assertIsNone(self.job.approval_for(self.job.layout[0]))
        self.assertEqual([a for a in self.job.history if a.signature.number == 1], [])

    def test_export_is_blocked_and_does_not_overwrite_package(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "press.zip"
            target.write_bytes(b"previous package")
            with self.assertRaisesRegex(ValueError, "Sheet 2 front right"):
                export_job(self.job, target)
            self.assertEqual(target.read_bytes(), b"previous package")

    def test_fits_after_moderate_creep_allows_sign_and_export(self):
        job = read_sample("field-notes.json")
        job.set_creep(CreepSettings(0.5, 1.0))  # max shift 0.5 mm << 32.75 mm gap
        approvals = [job.sign(n, f"Proof {n}") for n in (1, 2)]
        self.assertEqual([a.signer for a in approvals], ["Proof 1", "Proof 2"])
        self.assertEqual([f.signature for f in preflight(job)], [])
        with tempfile.TemporaryDirectory() as folder:
            target = export_job(job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                self.assertEqual(archive.namelist(), ["imposed.ps", "manifest.json"])


class ResignAndHistoryTests(unittest.TestCase):
    def test_only_signatures_with_displaced_content_lose_approval(self):
        job = read_sample("field-notes.json")
        # Capacity 4 -> every signature is one outer sheet: creep never moves
        # any 版心, so all existing approvals survive parameter changes.
        job4 = Job("Cap4", job.pages, job.stock, 4)
        digests = {}
        for number in (1, 2, 3):
            job4.sign(number, f"Proof {number}")
            digests[number] = fingerprint(job4.layout[number - 1])
        job4.set_creep(CreepSettings(0.5, 2.0))
        for number in (1, 2, 3):
            self.assertEqual(fingerprint(job4.layout[number - 1]), digests[number])
            approval = job4.approval_for(job4.layout[number - 1])
            self.assertIsNotNone(approval)
            self.assertEqual(approval.signer, f"Proof {number}")
        self.assertEqual(preflight(job4), ())

    def test_enabling_creep_invalidates_only_moved_sample_signatures(self):
        job = read_sample("field-notes.json")
        job.sign(1, "P1")
        job.sign(2, "P2")
        self.assertEqual([f.signature for f in preflight(job)], [])
        job.set_creep(CreepSettings(0.1, 1.0))
        # Both sample signatures carry pages on their nested (layer 1) sheets.
        self.assertIsNone(job.approval_for(job.layout[0]))
        self.assertIsNone(job.approval_for(job.layout[1]))
        self.assertEqual([f.signature for f in preflight(job)], [1, 2])

    def test_history_restores_exact_old_coordinates_and_parameters(self):
        job = read_sample("field-notes.json")
        job.set_creep(CreepSettings(0.1, 1.0))
        approval = job.sign(1, "Ellen Proof")
        old_p03 = approval.signature.sheets[1].front[1]
        self.assertEqual(old_p03.slot.page.revision, "r1")
        self.assertAlmostEqual(old_p03.trim.x, 245.15)
        self.assertEqual(approval.signature.creep.record(),
                         {"paper_thickness": 0.1, "factor": 1.0})

        # Retune the device: the live layout moves further and the proof lapses.
        job.set_creep(CreepSettings(0.3, 1.0))
        self.assertAlmostEqual(job.layout[0].sheets[1].front[1].trim.x, 244.95)
        self.assertIsNone(job.approval_for(job.layout[0]))

        # The archived approval still carries the old coordinates/parameters.
        archived = job.history[-1].signature
        self.assertAlmostEqual(archived.sheets[1].front[1].trim.x, 245.15)
        self.assertEqual(archived.creep.record(),
                         {"paper_thickness": 0.1, "factor": 1.0})

        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "creep-project.json"
            job.save(saved)
            reopened = Job.read(saved)
            self.assertEqual(reopened.record(), job.record())
            restored = next(a for a in reopened.history if a.signer == "Ellen Proof")
            self.assertAlmostEqual(restored.signature.sheets[1].front[1].trim.x, 245.15)
            self.assertEqual(restored.signature.creep.record(),
                             {"paper_thickness": 0.1, "factor": 1.0})
            # The new live parameters are restored as the current project config.
            self.assertEqual(reopened.creep.record(),
                             {"paper_thickness": 0.3, "factor": 1.0})

    def test_v1_proof_history_keeps_legacy_coordinates_without_creep(self):
        job = read_sample("field-notes-v1-proof-history.json")
        superseded = job.history[0].signature  # Signature 1, p03 r1
        active = job.approval_for(job.layout[1])  # Ivo Proof, signature 2
        self.assertEqual(active.signer, "Ivo Proof")
        self.assertNotIn("creep", superseded.snapshot())
        self.assertEqual(superseded.sheets[1].front[1].trim.x, 245.25)
        self.assertEqual(active.signature.sheets[1].front[1].trim.x, 245.25)
        # Changing current creep must not rewrite the archived V1 coordinates.
        job.set_creep(CreepSettings(0.12, 1.0))
        self.assertEqual(
            job.history[0].signature.sheets[1].front[1].trim.x, 245.25
        )
        with tempfile.TemporaryDirectory() as folder:
            saved = Path(folder) / "v1.json"
            job.save(saved)
            self.assertEqual(Job.read(saved).record(), job.record())

    def test_saved_project_records_creep_parameters(self):
        job = read_sample("field-notes.json")
        job.set_creep(CreepSettings(0.18, 1.25))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "project.json"
            job.save(path)
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(raw["creep"], {"paper_thickness": 0.18, "factor": 1.25})
            reopened = Job.read(path)
            self.assertEqual(reopened.creep, job.creep)

    def test_alternate_creep_record_shapes_are_accepted(self):
        raw = json.loads((SAMPLES / "field-notes.json").read_text(encoding="utf-8"))
        raw["creep_settings"] = {"thickness_mm": 0.2, "ratio": 2.0}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "alt.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            job = Job.read(path)
            self.assertEqual(job.creep.paper_thickness, 0.2)
            self.assertEqual(job.creep.factor, 2.0)
            self.assertAlmostEqual(job.layout[0].sheets[1].front[1].trim.x,
                                   245.25 - 0.4)  # layer 1 * 0.2 * 2

        raw = json.loads((SAMPLES / "field-notes.json").read_text(encoding="utf-8"))
        raw["stock"]["paper_thickness"] = 0.1
        raw["stock"]["device_factor"] = 1.5
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "stock-creep.json"
            path.write_text(json.dumps(raw), encoding="utf-8")
            job = Job.read(path)
            self.assertEqual(job.creep.paper_thickness, 0.1)
            self.assertEqual(job.creep.factor, 1.5)


class PressPackageCreepTests(unittest.TestCase):
    def test_manifest_and_postscript_carry_compensated_coordinates(self):
        job = read_sample("field-notes.json")
        job.set_creep(CreepSettings(0.1, 1.0))
        job.sign(1, "Proof 1")
        job.sign(2, "Proof 2")
        with tempfile.TemporaryDirectory() as folder:
            target = export_job(job, Path(folder) / "press.zip")
            with ZipFile(target) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                ps = archive.read("imposed.ps").decode("ascii")

        self.assertEqual(manifest["creep"], {"paper_thickness": 0.1, "factor": 1.0})
        row = manifest["signatures"][0]
        self.assertEqual(row["creep"], {"paper_thickness": 0.1, "factor": 1.0})
        inner_right = row["sheets"][1]["front"][1]  # Sheet 2 front right = p03
        self.assertEqual(inner_right["trim"]["x"], 245.15)
        self.assertEqual(inner_right["creep"], 0.1)
        outer_right = row["sheets"][0]["front"][1]  # Sheet 1 front right = p01
        self.assertEqual(outer_right["trim"]["x"], 245.25)
        self.assertNotIn("creep", outer_right)
        self.assertIn("245.15 50.5 translate", ps)
        self.assertIn("44.85 50.5 translate", ps)
        self.assertIn("245.25 50.5 translate", ps)
        self.assertIn("%%Page: S1-2-front 3\n", ps)


if __name__ == "__main__":
    unittest.main()
