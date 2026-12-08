# Basketball hoop print, 5 in tall

One hoop from `BBall Hoop.3dm` / `BBall Hoop.blend` (the one at −Y), made into a single closed, printable solid
**127.0 mm (5.000 in) tall**, scale about **1:39.3**, for the Bambu H2D with a 0.4 mm nozzle.

| | |
|---|---|
| Size | 41.9 × 113.3 × 127.0 mm (W × D × H) |
| Solid | 1 shell, 0 open edges, 0 non-manifold edges, about 600,000 triangles |
| Volume | 13.1 cm³ (about 16 g of PLA if printed solid; less with infill) |
| Bed contact | about 785 mm², the whole base underside, flat at z = 0 |

## Files

- `bball_hoop_print_5in.stl`: the print, in millimetres. Open it in Bambu Studio. It's 30 MB (14.5 MB zipped),
  too large for the Drive connector, so it's here only.
- `bball_hoop_print_5in.blend`: the same print (`Hoop_print`), plus `Original_scaled`. That's the original hoop,
  net included, scaled into the same frame and hidden in the "Reference (original, scaled)" collection.
- `build_print.py`, `build.log`: the build and its log. `check_print.py`: the builder's measurements and renders.
- `renders/`: the print, side by side with the original, the rim close-up, and the overhang map.

## What changed from the model, and why

- **The net is left out.** Its strands would be 0.07–0.12 mm thick at this scale, far below what a 0.4 mm nozzle can
  print. The rim keeps its net hooks.
- **Thin parts are thickened.** The rim, brackets, braces, backboard glass, boom, uprights, yoke plate, shot-clock
  panel and pole would be 0.4–1.1 mm at this scale, and most of the Rhino surfaces are open. They were rebuilt with a
  smooth surface exactly 0.36 mm out from their original surface all round, so plates come out at 0.72 mm and
  nothing is thinner than about 0.7 mm. The base, the only closed part at least 1.5 mm thick, keeps its exact surface:
  it follows the original within ±0.01 mm.
- **The base underside is flattened.** The model's underside is tilted by about 1 cm (0.3 mm at print scale), so
  only a strip would have touched the bed. Everything under the base within 0.5 mm of its lowest point was filled
  down to one flat bed plane. The base's rounded bottom edge was left as it was.
- **The two uprights are filled solid.** They're open-ended tubes in the model, and thickening sealed their ends,
  so the hollow inside was filled (131 mm³).
- **One uniform fit to the exact height.** Thickening added 0.35 mm at the top, so the finished solid was scaled
  by 0.9972 to make it exactly 127.0 mm. That makes the overall scale 1:39.3 instead of 1:39.2.

Accuracy against the original: the base is within ±0.01 mm of the original. Thickened parts sit at the 0.36 mm
offset; every point of the print is within 0.40 mm of the original surface. Only the net is missing.

## Checks

- **Builder's check:**
  - `check_stl.py`: 1 shell, 0 open, non-manifold, unmatched or degenerate.
  - `check_print.py` (log in `check.log`): wall thickness, overhangs, balance, and a comparison with the original.
- **Independent review (print-reviewer agent): PASS on round 2.**
  - Round 1 failed one point: the base, meant to be kept exactly, had grown by up to 0.18 mm, with voxel steps.
    Fixed by giving the base an exact signed-distance surface. That also fixed a half-voxel shift of the whole print.
  - Round 2 measured the base within ±0.01 mm of the original, and every thickened part 0.35–0.38 mm out. It found
    no wall under 0.6 mm (the thinnest real part is the shot-clock panel at 0.715 mm), one connected piece, and
    nothing missing but the net.
  - Cosmetic only: a few under-0.2 mm lips and a 0.13 mm step along the base's bottom edge. They're below layer
    and nozzle size.

## Printing (Bambu Studio)

- **Orientation:** upright, as it comes in, standing on the base.
- **Supports: needed.** Tree supports (auto) at the default 30° threshold. About 5% of the surface overhangs more
  than 45°: under the boom and its braces, under the backboard and its frame, under the rim, and under the shot-clock
  box. The boom sits about 72 mm up, so these are tall supports.
- **Brim:** 3–5 mm recommended. The base is the only contact, and the model is 127 mm tall.
- **Layers:** 0.12 mm (fine) or 0.16 mm; 2–3 walls; 15% infill.

## Known issue: it will tip forward standing alone

The centre of mass is about 4 mm in front of the base, because the boom, backboard and shot clock overhang it by
about 75 mm. It prints fine, because it's held to the bed. Once it's off the bed it won't stand on its own. Ways to
fix that: glue the base to a small plate or block, or ask for a version with a thin display plate that runs under
the backboard.

## Rebuild

Cloud session with `claude-skills` attached (arena-print-cloud's cloud Blender, plus scipy and scikit-image):

```bash
source /home/user/claude-skills/.claude/skills/arena-print-cloud/scripts/cloud/env.sh
"$V/bin/pip" install -q "numpy==2.5.5" "scipy==1.18.1" "scikit-image==0.26.0"   # keep bpy's numpy
blender -b "BBall Hoop.blend" --python prints/bball-hoop/build_print.py -- out.blend out.stl 127
```

The last argument is the height in mm.
