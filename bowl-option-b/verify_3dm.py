# Compare the written .3dm against the Blender scene: objects per layer path, faces, vertices, bbox, names, materials.
import sys, collections, bpy, rhino3dm as r
argv = sys.argv[sys.argv.index("--") + 1:]
f = r.File3dm.Read(argv[0]); sc = bpy.data.scenes[argv[1]]
print("UNITS", f.Settings.ModelUnitSystem, "| objects", len(f.Objects), "| layers", len(f.Layers), "| materials", len(f.Materials))
# layer full paths
lay = {L.Index: L for L in f.Layers}; byid = {str(L.Id): L for L in f.Layers}
def path(L):
    p = [L.Name]
    while str(L.ParentLayerId) in byid: L = byid[str(L.ParentLayerId)]; p.append(L.Name)
    return " > ".join(reversed(p))
def bpath(c):
    out = []
    def walk(parent, trail):
        for ch in parent.children:
            if ch == c: out.append(trail + [ch.name]); return True
            if walk(ch, trail + [ch.name]): return True
    walk(sc.collection, []); return " > ".join(out[0]) if out else "Scene Collection"
# 3dm side
cnt3 = collections.Counter(); faces3 = verts3 = 0; names3 = collections.Counter(); off = 0
lo = [1e18]*3; hi = [-1e18]*3
for ob in f.Objects:
    g = ob.Geometry; a = ob.Attributes
    cnt3[path(lay[a.LayerIndex])] += 1; names3[a.Name] += 1
    faces3 += len(g.Faces); verts3 += len(g.Vertices)
    if not a.Visible: off += 1
    bb = g.GetBoundingBox()
    for i, v in enumerate((bb.Min.X, bb.Min.Y, bb.Min.Z)): lo[i] = min(lo[i], v)
    for i, v in enumerate((bb.Max.X, bb.Max.Y, bb.Max.Z)): hi[i] = max(hi[i], v)
# blender side
cntb = collections.Counter(); facesb = vertsb = 0; namesb = collections.Counter(); multi = 0
blo = [1e18]*3; bhi = [-1e18]*3
for o in sc.objects:
    if o.type != 'MESH': continue
    if len(o.users_collection) > 1: multi += 1
    cntb[bpath(o.users_collection[0])] += 1; namesb[o.name] += 1
    facesb += len(o.data.polygons); vertsb += len(o.data.vertices)
    for v in o.data.vertices:
        w = o.matrix_world @ v.co
        for i in range(3): blo[i] = min(blo[i], w[i]); bhi[i] = max(bhi[i], w[i])
print(f"OBJECTS 3dm {len(f.Objects)} vs blender {sum(cntb.values())} | in >1 collection: {multi} | hidden in 3dm: {off}")
print(f"FACES 3dm {faces3} vs blender {facesb} | VERTS 3dm {verts3} vs blender {vertsb}")
print("BBOX 3dm   ", [round(x,3) for x in lo], [round(x,3) for x in hi])
print("BBOX blend ", [round(x,3) for x in blo], [round(x,3) for x in bhi])
print("SIZE (m)   ", [round(hi[i]-lo[i],3) for i in range(3)])
print("NAMES match:", names3 == namesb)
bad = {k: (cnt3.get(k), cntb.get(k)) for k in set(cnt3) | set(cntb) if cnt3.get(k) != cntb.get(k)}
print("LAYER COUNTS match:", not bad, bad if bad else "")
for k in sorted(cnt3): print(f"  {cnt3[k]:4d}  {k}")
print("LAYERS:"); [print("   ", path(L), "| colour", tuple(L.Color)[:3], "| on" if L.Visible else "| OFF") for L in f.Layers]
print("MATERIALS:", [(m.Name, tuple(m.DiffuseColor)[:3]) for m in f.Materials])
