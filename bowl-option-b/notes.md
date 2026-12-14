# Bowl Option B: Blender scene to Rhino .3dm

`bowl_option_b_mesh.3dm` is the main bowl scene ("Scene") from `test_print_1-800_6.blend`, written for Rhino 7. Rhino 7 and 8 can both open it. The 1:800 print scene was left out.

## What's in it
- **Meshes, not NURBS.** There are 2,636 mesh objects, 26,123 faces (12,133 triangles and 13,990 quads).
- **Layers.** The Blender collection tree comes across as the same nested Rhino layers. For example: `test.3dm > 20260814_Opt 5_Full Sweep V2 JB OPTION B > Upper Bowl > 2 Tier Tier 6`. Empty collections are left out.
- **Names.** Every object keeps its Blender name, such as `Brep.332`.
- **Materials.** The 13 Blender materials become Rhino materials with the same names and colours. Each object is set to use its material.
- **Colours.**
  - Each layer takes the most common material colour of its objects.
  - Objects whose colour differs from their layer's carry their own object colour.
  - The black parts are black in Blender too: it's the "Courtside Seats" material, used by 944 objects.
- **Units.** Metres. The extents are 104.39 × 122.43 × 28.52 m, the same as Blender.

## Checks (`convert_and_verify.log`)
- I read the file back with rhino3dm and compared it with the Blender scene. Object count, face and vertex counts, names, objects per layer path and the bounding box all match exactly.
- I re-imported it with the rhino-to-blender converter and rendered it next to the original from the same views (`renders/blender_*` vs `renders/3dm_*`). The renders match. The only differences are shading on 42 meshes the re-import smooths.

## Converting to NURBS in Rhino
The bowl is mostly flat risers and treads, so this works well:
1. Run `MeshToNURB` on a layer at a time.
2. Run `MergeAllCoplanarFaces` to turn each flat strip of triangles back into one face.

## Rebuild
Run this with the cloud Blender:

    blender -b test_print_1-800_6.blend --python blend_to_3dm.py -- bowl_option_b_mesh.3dm Scene 7
    blender -b test_print_1-800_6.blend --python verify_3dm.py -- bowl_option_b_mesh.3dm Scene

The cloud Blender is Blender 5.2.5 as the bpy module, with rhino3dm 8.35.0.

# Roof trusses (`bowl_option_b_trusses.3dm`)

This is the same bowl with long-span roof trusses added, built with `add_truss.py`. The bowl itself is unchanged; `verify_truss.py` checks this mesh by mesh.

## Layout
- **8 Pratt trusses** span the bowl's short way (x). They are 15 m apart along y.
- Two of them straddle centre court at y = ±7.5 m, so a centre-hung board can hang between them.
- Each truss bears at the bowl's back edge.

| Truss | y (m) | Span (m) | Panels |
|---|---|---|---|
| RT1 / RT8 | ∓52.5 | 65.8 / 66.5 | 10 |
| RT2 / RT7 | ∓37.5 | 94.5 / 95.0 | 14 |
| RT3 / RT6 | ∓22.5 | 103.0 | 16 |
| RT4 / RT5 | ∓7.5 | 104.4 | 16 |

- **Chords:** parallel, 9 m apart centre to centre (about span/12). The bottom chord is at 33.0 m and the top chord at 42.0 m.
- **Clearance:** the underside of the bottom chord is 32.7 m above the court and 4.18 m above the top-row tread (28.52 m).
  - A bottom chord at 30 m would have been at head height for people standing in the top row.
- **Pipe sizes:** chords Ø 0.60 m, verticals and diagonals Ø 0.35 m. These are massing sizes, not engineered ones.

## In Rhino
- **Layers:** `Roof Trusses (added)` has three sublayers:
  - `Chords` and `Webs`: NURBS extrusions (capped round pipes, closed solids), with the material "Truss Steel".
  - `Centerlines`: one line per member. Run `Pipe` or a structural plug-in on these to swap in real sections.
- **Groups:** each truss is a group (RT1 to RT8), so one click selects a whole truss.
- **Names and user text:** members are named like `RT4_Diagonal_03`. Each carries user text: `truss`, `member`, `length_m`, `diameter_m`. Use `GetUserText` or a block attribute report to pull lengths for a take-off.
  - Total length: chords 1,473 m, webs 2,329 m.

## Not included
- Bracing between trusses, purlins and roof deck.
- Framing for the roof ends beyond RT1 and RT8 (y beyond ±52.5 m).
- Columns under the bearing points.

## Changing it
All the settings are at the top of `add_truss.py`: spacing, straddling or on the centre line, bottom chord height, depth, panel length, pipe sizes and end extension. Change them, then run:

    python add_truss.py bowl_option_b_mesh.3dm bowl_option_b_trusses.3dm
    python verify_truss.py bowl_option_b_mesh.3dm bowl_option_b_trusses.3dm

Both scripts need rhino3dm, numpy and scipy.
