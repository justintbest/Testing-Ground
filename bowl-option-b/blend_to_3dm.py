# Blender scene -> Rhino .3dm (meshes), keeping the collection tree as nested layers, object names,
# materials (as Rhino materials) and colours, in the scene's real units.
#   blender -b file.blend --python blend_to_3dm.py -- <out.3dm> [scene name] [rhino version, default 7]
import sys, collections
import bpy
import rhino3dm as r

argv = sys.argv[sys.argv.index("--") + 1:]
OUT = argv[0]
SCENE = argv[1] if len(argv) > 1 else bpy.context.scene.name
VERSION = int(argv[2]) if len(argv) > 2 else 7

sc = bpy.data.scenes[SCENE]
us = sc.unit_settings
UNIT = {"METERS": ("Meters", 1.0), "MILLIMETERS": ("Millimeters", 1000.0), "CENTIMETERS": ("Centimeters", 100.0)}
unit_name, per_m = UNIT.get(us.length_unit, ("Meters", 1.0))
S = us.scale_length * per_m            # Blender units -> output units
print(f"SCENE '{SCENE}': units {us.system} {us.length_unit} scale {us.scale_length} -> Rhino {unit_name} (x{S})")

f = r.File3dm()
f.Settings.ModelUnitSystem = getattr(r.UnitSystem, unit_name)

def rgb(c):
    return (int(round(c[0] * 255)), int(round(c[1] * 255)), int(round(c[2] * 255)), 255)

# materials -> Rhino materials
mat_index = {}
for m in bpy.data.materials:
    rm = r.Material(); rm.Name = m.name; rm.DiffuseColor = rgb(m.diffuse_color)
    mat_index[m.name] = f.Materials.Add(rm)

# collection tree -> nested layers (hidden or excluded collections become layers that are off)
layer_of = {}
counts = collections.Counter()
def first_mat_color(coll):
    cnt = collections.Counter()
    for o in coll.objects:
        if o.type == 'MESH' and o.data.materials and o.data.materials[0]:
            cnt[tuple(o.data.materials[0].diffuse_color[:3])] += 1
    return cnt.most_common(1)[0][0] if cnt else (0.6, 0.6, 0.6)
def lc_of(lc, coll):
    if lc.collection is coll:
        return lc
    for ch in lc.children:
        x = lc_of(ch, coll)
        if x: return x
def add_layers(coll, parent_id, vl):
    for ch in coll.children:
        if not any(o.type == 'MESH' for o in ch.all_objects):   # nothing to put on it: skip the empty layer
            continue
        L = r.Layer(); L.Name = ch.name; L.Color = rgb(first_mat_color(ch))
        if parent_id is not None:
            L.ParentLayerId = parent_id
        lc = lc_of(vl.layer_collection, ch)
        L.Visible = not (ch.hide_viewport or (lc and (lc.exclude or lc.hide_viewport)))
        idx = f.Layers.Add(L)
        layer_of[ch.name] = idx
        add_layers(ch, f.Layers[idx].Id, vl)
add_layers(sc.collection, None, sc.view_layers[0])
if sc.collection.objects:
    L = r.Layer(); L.Name = "Scene Collection"; layer_of[sc.collection.name] = f.Layers.Add(L)

# meshes
dg = sc.view_layers[0].depsgraph
n_obj = n_faces = n_ngon = 0
skipped = collections.Counter()
for o in sc.objects:
    if o.type != 'MESH':
        skipped[o.type] += 1
        continue
    ev = o.evaluated_get(dg) if o.modifiers else o
    me = ev.to_mesh() if o.modifiers else o.data
    M = o.matrix_world
    rmesh = r.Mesh()
    for v in me.vertices:
        co = M @ v.co
        rmesh.Vertices.Add(co.x * S, co.y * S, co.z * S)
    me.calc_loop_triangles()
    tris_of = collections.defaultdict(list)
    for t in me.loop_triangles:
        tris_of[t.polygon_index].append(t.vertices)
    for p in me.polygons:
        vs = p.vertices
        if len(vs) == 3:
            rmesh.Faces.AddFace(vs[0], vs[1], vs[2])
        elif len(vs) == 4:
            rmesh.Faces.AddFace(vs[0], vs[1], vs[2], vs[3])
        else:                                   # n-gon: its triangles
            n_ngon += 1
            for t in tris_of[p.index]:
                rmesh.Faces.AddFace(t[0], t[1], t[2])
    rmesh.Normals.ComputeNormals()
    rmesh.Compact()
    a = r.ObjectAttributes()
    a.Name = o.name
    coll = o.users_collection[0] if o.users_collection else sc.collection
    a.LayerIndex = layer_of.get(coll.name, 0)
    mat = me.materials[0] if len(me.materials) and me.materials[0] else None
    if mat:
        a.MaterialSource = r.ObjectMaterialSource.MaterialFromObject
        a.MaterialIndex = mat_index[mat.name]
        layer_col = f.Layers[a.LayerIndex].Color
        if rgb(mat.diffuse_color)[:3] != tuple(layer_col)[:3]:
            a.ColorSource = r.ObjectColorSource.ColorFromObject
            a.ObjectColor = rgb(mat.diffuse_color)
    if o.hide_viewport or o.hide_get(view_layer=sc.view_layers[0]):
        a.Visible = False
    f.Objects.AddMesh(rmesh, a)
    if o.modifiers:
        ev.to_mesh_clear()
    n_obj += 1; n_faces += len(me.polygons)
    counts[coll.name] += 1

f.Write(OUT, VERSION)
print(f"WROTE {OUT} (Rhino {VERSION} format): {n_obj} mesh objects, {n_faces} polygons ({n_ngon} n-gons split), "
      f"{len(f.Layers)} layers, {len(f.Materials)} materials; skipped {dict(skipped)}")
for name, n in sorted(counts.items()):
    print(f"  LAYER {name}: {n} objects")
