# Check a trussed .3dm against the bowl-only .3dm: bowl unchanged, truss members valid, groups, user text, clearance.
#   python verify_truss.py <bowl.3dm> <bowl_with_trusses.3dm>
import sys, collections, hashlib
import numpy as np, rhino3dm as r
A, B = r.File3dm.Read(sys.argv[1]), r.File3dm.Read(sys.argv[2])
def meshes(f):
    out = {}
    for o in f.Objects:
        g = o.Geometry
        if isinstance(g, r.Mesh):
            V = np.array([[g.Vertices[i].X, g.Vertices[i].Y, g.Vertices[i].Z] for i in range(len(g.Vertices))])
            F = np.array([list(g.Faces[i]) for i in range(len(g.Faces))])
            out[(o.Attributes.Name, str(o.Attributes.Id))] = (hashlib.sha1(V.round(6).tobytes() + F.tobytes()).hexdigest(),
                                                   f.Layers[o.Attributes.LayerIndex].Name, V)
    return out
ma, mb = meshes(A), meshes(B)
same = ma.keys() == mb.keys() and all(ma[k][:2] == mb[k][:2] for k in ma)
print(f"BOWL: {len(ma)} meshes before, {len(mb)} after, geometry + layer identical: {same}")
bowl_top = max(v[2][:, 2].max() for v in mb.values())
byid = {str(L.Id): L for L in B.Layers}
def path(L):
    p = [L.Name]
    while str(L.ParentLayerId) in byid: L = byid[str(L.ParentLayerId)]; p.append(L.Name)
    return " > ".join(reversed(p))
kinds = collections.Counter(); bad = []; no_mesh = 0; groups = collections.Counter(); zmin = 1e9; per_layer = collections.Counter()
missing_text = 0; pratt_bad = 0
for o in B.Objects:
    g = o.Geometry; a = o.Attributes
    if isinstance(g, r.Mesh): continue
    kinds[type(g).__name__] += 1; per_layer[path(B.Layers[a.LayerIndex])] += 1
    for gi in (a.GetGroupList() or []): groups[B.Groups[gi].Name] += 1
    if not all(a.GetUserString(k) for k in ("truss", "member", "length_m", "diameter_m")): missing_text += 1
    if isinstance(g, r.Extrusion):
        if not (g.IsValid and g.IsSolid): bad.append(a.Name)
        m = g.GetMesh(r.MeshType.Render)
        if m is None: no_mesh += 1
        else: zmin = min(zmin, min(m.Vertices[i].Z for i in range(len(m.Vertices))))
        zmin = min(zmin, g.GetBoundingBox().Min.Z)
        # Pratt check: each diagonal's lower end is nearer midspan than its upper end
        if "Diagonal" in a.Name:
            p0, p1 = g.PathStart, g.PathEnd
            lo, hi = (p0, p1) if p0.Z < p1.Z else (p1, p0)
            if abs(lo.X) >= abs(hi.X): pratt_bad += 1
print("ADDED:", dict(kinds), "| invalid or not solid:", bad or 0, "| without render mesh:", no_mesh, "| missing user text:", missing_text)
for k in sorted(per_layer): print(f"  {per_layer[k]:4d}  {k}")
print("GROUPS:", dict(sorted(groups.items(), key=lambda kv: int(kv[0][2:]))))
print("PRATT: diagonals sloping the wrong way:", pratt_bad)
print(f"CLEARANCE: lowest truss point {zmin:.3f} m, bowl's highest point {bowl_top:.3f} m, gap {zmin - bowl_top:.3f} m")
print("UNITS:", B.Settings.ModelUnitSystem)
