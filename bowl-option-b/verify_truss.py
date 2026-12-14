# Check a trussed .3dm against the bowl-only .3dm: bowl unchanged, truss members valid, pipes true to their
# centrelines, webs ending on the chords, groups, user text, clearance.
#   python verify_truss.py <bowl.3dm> <bowl_with_trusses.3dm>
import sys, os, collections, hashlib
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
def P(p): return np.array([p.X, p.Y, p.Z])
def near(cl, q):
    """closest point on a centreline (an arc or a straight line) to the point q"""
    if isinstance(cl, r.ArcCurve):
        return P(cl.Arc.ClosestPoint(r.Point3d(*map(float, q))))
    a, b = P(cl.PointAtStart), P(cl.PointAtEnd); t = np.clip(np.dot(q - a, b - a) / np.dot(b - a, b - a), 0, 1)
    return a + t * (b - a)
kinds = collections.Counter(); bad = []; no_mesh = 0; groups = collections.Counter(); zmin = 1e9; per_layer = collections.Counter()
missing_text = 0; pratt_bad = 0; open_tubes = 0; apex = {}
solids, centre = {}, {}
for o in B.Objects:
    g = o.Geometry; a = o.Attributes
    if isinstance(g, r.Mesh): continue
    kinds[type(g).__name__] += 1; per_layer[path(B.Layers[a.LayerIndex])] += 1
    for gi in (a.GetGroupList() or []): groups[B.Groups[gi].Name] += 1
    if not all(a.GetUserString(k) for k in ("truss", "member", "length_m", "diameter_m")): missing_text += 1
    if isinstance(g, (r.Extrusion, r.Brep)):
        solids[a.Name] = (g, float(a.GetUserString("diameter_m")) / 2)
        if not g.IsValid: bad.append(a.Name)
        if isinstance(g, r.Extrusion):
            if not g.IsSolid: bad.append(a.Name)
            ms = [g.GetMesh(r.MeshType.Render)]
        else:
            if not g.IsSolid: open_tubes += 1
            ms = [g.Faces[i].GetMesh(r.MeshType.Render) for i in range(len(g.Faces))]
        if any(m is None for m in ms): no_mesh += 1; continue
        Z = [m.Vertices[i].Z for m in ms for i in range(len(m.Vertices))]
        zmin = min(zmin, min(Z))
        if "Chord" in a.Name: apex[a.Name] = max(Z)
        if "Diagonal" in a.Name:   # Pratt: each diagonal's lower end is nearer midspan than its upper end
            p0, p1 = g.PathStart, g.PathEnd
            lo, hi = (p0, p1) if p0.Z < p1.Z else (p1, p0)
            if abs(lo.X) >= abs(hi.X): pratt_bad += 1
    else:
        centre[a.Name[:-3]] = g          # "..._CL"
# arched chords: the NURBS pipe surface sits exactly one radius from its centreline arc
dev = []
for name, (g, rad) in solids.items():
    if not isinstance(g, r.Brep): continue
    S = g.Faces[0]; cl = centre[name]
    du, dv = S.Domain(0), S.Domain(1)
    for u in np.linspace(du.T0, du.T1, 41):
        for v in np.linspace(dv.T0, dv.T1, 9):
            q = P(S.PointAt(u, v))
            dev.append(abs(np.linalg.norm(q - near(cl, q)) - rad))
# every web member ends on a chord centreline of its own truss
gap = []
for name, (g, rad) in solids.items():
    if "Vertical" not in name and "Diagonal" not in name: continue
    tr = name.split("_")[0]
    for end in (g.PathStart, g.PathEnd):
        best = 1e9
        for ch in ("TopChord", "BottomChord"):
            best = min(best, np.linalg.norm(P(end) - near(centre[f"{tr}_{ch}"], P(end))))
        gap.append(best)
print("ADDED:", dict(kinds), "| invalid:", bad or 0, "| without render mesh:", no_mesh, "| missing user text:", missing_text,
      "| arched chords (open-ended tubes):", open_tubes)
for k in sorted(per_layer): print(f"  {per_layer[k]:4d}  {k}")
print("GROUPS:", dict(sorted(groups.items(), key=lambda kv: int(kv[0][2:]))))
print("PRATT: diagonals sloping the wrong way:", pratt_bad)
if dev: print(f"ARC PIPES: surface distance from centreline arc minus radius, max {max(dev):.2e} m over {len(dev)} samples")
print(f"NODES: web ends to nearest chord centreline, max {max(gap):.2e} m over {len(gap)} ends")
tops = sorted({k.split('_')[0]: v for k, v in apex.items() if 'TopChord' in k}.items(), key=lambda kv: int(kv[0][2:]))
print("TOP CHORD HIGHEST POINT (pipe top):", ", ".join(f"{k} {v:.2f} m" for k, v in tops))
print(f"CLEARANCE: lowest truss point {zmin:.3f} m, bowl's highest point {bowl_top:.3f} m, gap {zmin - bowl_top:.3f} m")
print("UNITS:", B.Settings.ModelUnitSystem)
sys.stdout.flush(); os._exit(0)
