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
