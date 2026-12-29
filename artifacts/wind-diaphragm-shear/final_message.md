The submission is complete and verified. Final state of the package:

## Deliverable: `/filesystem/final_batch4__structural_task5_wind_diaphragm_shear__blind/output/submission.zip`

Contains exactly the five required files:

**1. `lateral_schedule.xlsx`** — nine worksheets, no blanks/placeholders, exact issued column headings:
- **DeckZones** (12 zones, 4 deck types: D22-36/4-2, 4-4, 7-2, 7-4; G′ ×1.15 span adjustment in Z22), **ChordSchedule** (12 lines: PL3x3/8 + PL12x1 at C-E2), **Piers** (73 cantilever piers, k per criteria 5.5), **ShearWalls** (72 rows), **Diaphragm** (216 quarter-point station shears), **Chords** (144), **Drift** (24), **Convergence** (L1/L2/L3), **Cost** — **installed cost $208,357.73** vs the $310,000 OBD cap.

**2. `diaphragm_plan.dxf`** — two plan views on the building grid (ft), TRANSVERSE (W01) and LONGITUDINAL (W03) labelled, with all seven required layers (S-DIAP-SHEAR / -ZONE / S-WALL-REAC / S-CHRD / S-COLL / S-ANNO-TEXT / S-GRID), quarter-point shear diagrams, wall reactions, zones, chords/collectors, and "ALL LOADS SHOWN ARE ASD" on its face.

**3. `constraint_register.xlsx`** — 85 rows on sheet `Register`; every document/clause programmatically verified present in the corpus (no superseded revisions, no other building's study).

**4. `calculations.pdf`** — 5 portrait pages, all criteria-11.1 sections (wind pressures, parapet lever transfer, reactions, shears, chord forces, shear wall loads, design basis) plus VE-1 verification and convergence; ASD basis stated on its face.

**5. `design_basis.md`** — the two required tables (exact item names incl. `asbuilt_opening_panel: S14` field-cut opening; governing scenarios S/W05, E/W03, N1/W01, W/W07, N2/W01, E2/W07) and 10 documented conflicts (Kzt 1.00→1.19, V 105→115 mph, as-built geometry over 2024 schedule, deck-span adjustment, etc.).

**Key results (all ASD, DIAPH-MT L2):** q_h = 28.74 psf (V=115 mph, Kzt=1.19, Ke=0.867); deflection 0.515 ≤ 0.55 in; pier drift 0.040 ≤ 0.84 in; zone utilisation ≤ 0.90; B1 base ≤ 0.96; chord forces ≤ 0.21 of allowable; convergence 0.20% ≤ 5%. Verified independently: FE force balance exact (applied = spring reactions to 0.001 kip), W01 totals recomputed from the raw coefficient CSV, VE-1 reproduced within 0.2%.