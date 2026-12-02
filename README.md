# FolioImpose

A desktop workbench for imposing an approved manuscript into nested single-fold booklets. The bundled job and artwork are synthetic. The app uses Python 3.11 and the standard library. Install Tk with your Python distribution if it is packaged separately (for example, `python3-tk` on Debian). Run from the repository root.

```text
python -B -m folioimpose
python -B -m unittest discover -s tests -v
```

A graphical desktop is required for the app. The tests run without a display or network.

## Review and release the sample

1. Select **Tide Window** in the approved manuscript. It belongs to signature 1, sheet 2, front right. Switch to **Back** and **Folded** to inspect the reverse and the binding order.
2. Use **Sign signature** for signature 1 and signature 2. The latter contains logical pages 9–11 followed by five padding slots.
3. Select logical page 3 and use **Replace selected page** with `samples/tide-window-r2.json`. Page 3 remains in front right on the second sheet. Signature 1 requires a new proof. Signature 2 keeps its approval. **Proof history** opens the original signed artwork and paper geometry. **Current layout** returns to the live project.
4. Sign signature 1 again, review **Preflight**, then choose **Export press package**. The resulting ZIP contains artwork in `imposed.ps` and the associated signed geometry in `manifest.json`. Save the working state with **Save as** and reopen the JSON project later.
5. The alternate material `samples/wide-tide-map-r3.json` exceeds its printable panel and causes preflight to block approval and export. **Paper & fold** lets you change dimensions, edge allowance, device turnover and signature capacity.
6. For thick stock in nested 套帖 signatures, open **Creep compensation**. Set the paper caliper (mm) and the independent device creep factor; the dialog previews the spine-ward shift of every sheet in the selected signature. Layer 1 (the outermost sheet) keeps its original coordinates; each deeper layer shifts by `layer_index × paper_thickness × factor`, and the same shift is applied to both sides of that sheet so the leaf aligns after folding. If a compensated 版心 crosses the face fold line or a printable boundary, **Preflight** names the signature, sheet, side and panel (版位), and **Sign signature** and **Export press package** are blocked. Changing creep parameters only drops approvals whose page rectangles actually moved; capacity-4 signatures (one outer sheet) and padding-only nested sheets stay approved. Signed proofs embed the exact creep parameters and coordinates in their snapshot, so **Proof history** and saved/reopened projects restore the old coordinates verbatim. The bundled `samples/field-notes-creep.json` is a signed example with 0.12 mm stock and factor 1.0.

## Creep compensation model

- Coordinates stay top-left millimetres with the fold at `stock.width / 2`. A left-panel trim moves right by the layer delta; a right-panel trim moves left by the same amount. The vertical (top/bottom) geometry is unchanged.
- `CreepSettings(paper_thickness, factor)` lives in `folioimpose.creep` (aliases `CreepConfig`, `CreepParameters`, `Creep`); `creep_compensation(layer_index, paper_thickness, factor=1.0)` is the pure formula. `plan(...)` / `impose_signature(...)` accept a `CreepSettings` (or a record) as their last argument; `Job.set_creep(...)` and `Job.configure(..., creep=...)` re-impose.
- Project JSON gains an optional top-level `"creep": {"paper_thickness": ..., "factor": ...}`. Projects and proof snapshots without it reproduce the original uncompensated layout exactly, so V1 history files and digests remain valid. A signature snapshot only carries a `"creep"` block (and displaced placements carry a `"creep"` shift) when real page trim moved; otherwise its fingerprint is unchanged and its approval survives parameter edits.
- Preflight `Finding` rows carry structured `sheet`, `side`, `panel` and `boundary` (`"fold"` or `"printable"`) fields in addition to the human-readable message. The PostScript and `manifest.json` consume the compensated trim rectangles; the manifest also records the effective creep settings.

## Project and press conventions

- V1 JSON projects embed the logical pages, current stock, signed history and the active approval digests. `samples/field-notes-v1-proof-history.json` is a V1 fixture with an active signature 2 proof and a superseded signature 1 proof after changing p03 to r2.
- The device convention starts with the laid-flat front face, origin at top left. Long turnover uses a vertical flip axis. Short turnover uses the horizontal flip axis, so viewing the reverse uses swapped slots and 180° artwork rotation relative to long turnover.
- Printed artwork is synthetic printable ASCII. The PostScript emits each sheet's front then back at media size. Feed orientation follows the manifest's turnover setting. Review duplex and media setup with the press operator.
- The sheet's fold bisects the stock. Trim is centered in the printable half after accounting for the outside allowance. The manifest uses top-left millimetres. PostScript converts them to bottom-left coordinates in printer points.
- Each binding slot appears once on a physical side. Unused end slots are padding. An edit invalidates each changed signature until it is signed again. The last approved artwork remains available in proof history, including after saving and reopening.
