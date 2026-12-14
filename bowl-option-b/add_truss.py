# Add long-span roof trusses over the bowl to a .3dm, as real Rhino geometry:
#   - every member is a NURBS extrusion (round pipe, capped, solid), with a render mesh so it shows at once
#   - every member also has its centreline (a line) on its own layer, for re-piping or analysis in Rhino
#   - each truss is a Rhino group (RT1, RT2 ...), so one click selects a whole truss
#   - user text on every member: truss, member, length_m, diameter_m
# Trusses are planar Pratt trusses (verticals + diagonals sloping down toward midspan), parallel chords,
# spanning the bowl's short plan direction and bearing at the bowl's back edge.
#   python add_truss.py <in.3dm> <out.3dm>
import sys, os, math, collections
import numpy as np
import rhino3dm as r
from scipy.spatial import ConvexHull

# ---- settings (metres) ----
SPACING = 15.0          # between trusses, along the bowl's long plan direction
STRADDLE_CENTRE = True  # True: two trusses straddle centre court (pick points for a centre-hung board); False: one on the centre line
MIN_SPAN_FRACTION = 0.6 # leave out trusses shorter than this fraction of the widest span (the bowl ends)
BOTTOM_CHORD_Z = 33.0   # bottom chord centreline above the court (the top-row tread is at 28.52)
DEPTH = 9.0             # chord centre to chord centre (about span / 12)
PANEL = 6.5             # target panel length; rounded to an even number of panels per truss
END_OFFSET = 0.0        # extend each end past the bowl's back edge
CHORD_D = 0.60          # chord pipe diameter
WEB_D = 0.35            # vertical and diagonal pipe diameter
SEGMENTS = 24           # sides of the render mesh around each pipe
COLOR = (205, 80, 40, 255)
TOP = "Roof Trusses (added)"

IN, OUT = sys.argv[1], sys.argv[2]
f = r.File3dm.Read(IN)
n_before = len(f.Objects)

# ---- the bowl: plan outline (convex hull) and highest point ----
P = []
for o in f.Objects:
    g = o.Geometry
    if isinstance(g, r.Mesh):
        P.append(np.array([[g.Vertices[i].X, g.Vertices[i].Y, g.Vertices[i].Z] for i in range(len(g.Vertices))]))
P = np.vstack(P)
hull = P[ConvexHull(P[:, :2]).vertices, :2]
size = P.max(0) - P.min(0)
SPAN_AX = 0 if size[0] <= size[1] else 1        # trusses span the short way
REP_AX = 1 - SPAN_AX
bowl_top = float(P[:, 2].max())

def hull_range(c):
    """where the line (REP_AX = c) crosses the hull outline: (min, max) along SPAN_AX"""
    hits = []
    for i in range(len(hull)):
        a, b = hull[i], hull[(i + 1) % len(hull)]
        if (a[REP_AX] - c) * (b[REP_AX] - c) <= 0 and a[REP_AX] != b[REP_AX]:
            t = (c - a[REP_AX]) / (b[REP_AX] - a[REP_AX])
            hits.append(a[SPAN_AX] + t * (b[SPAN_AX] - a[SPAN_AX]))
    return (min(hits), max(hits)) if len(hits) >= 2 else None

lo_r, hi_r = P[:, REP_AX].min(), P[:, REP_AX].max()
centre = 0.0
k0 = 0.5 if STRADDLE_CENTRE else 0.0
cands = sorted({centre + s * (k + k0) * SPACING for k in range(0, 40) for s in (-1, 1)})
cands = [c for c in cands if lo_r < c < hi_r]
widest = max(hi - lo for hi, lo in [(hull_range(c)[1], hull_range(c)[0]) for c in cands if hull_range(c)])
positions = [c for c in cands if hull_range(c) and (hull_range(c)[1] - hull_range(c)[0]) >= MIN_SPAN_FRACTION * widest]

def pt(s, rep, z):
    v = [0.0, 0.0, z]; v[SPAN_AX] = s; v[REP_AX] = rep
    return np.array(v)

# ---- layers, material ----
def add_layer(name, parent=None, color=COLOR):
    L = r.Layer(); L.Name = name; L.Color = color
    if parent is not None: L.ParentLayerId = f.Layers[parent].Id
    return f.Layers.Add(L)
L_top = add_layer(TOP)
L_chord = add_layer("Chords", L_top)
L_web = add_layer("Webs", L_top)
L_cl = add_layer("Centerlines", L_top, (90, 30, 15, 255))
mat = r.Material(); mat.Name = "Truss Steel"; mat.DiffuseColor = COLOR
M_steel = f.Materials.Add(mat)

keep_alive = []          # rhino3dm frees a mesh given to SetMesh twice: keep them all until the file is written

def pipe_mesh(a, b, rad):
    d = b - a; L = np.linalg.norm(d); ax = d / L
    up = np.array([0.0, 0.0, 1.0]) if abs(ax[2]) < 0.9 else np.array([0.0, 1.0, 0.0])
    u = np.cross(ax, up); u /= np.linalg.norm(u); v = np.cross(ax, u)
    m = r.Mesh()
    for end in (a, b):
        for k in range(SEGMENTS):
            t = 2 * math.pi * k / SEGMENTS
            p = end + rad * (math.cos(t) * u + math.sin(t) * v)
            m.Vertices.Add(*map(float, p))
    for end in (a, b):
        m.Vertices.Add(*map(float, end))
    ca, cb = 2 * SEGMENTS, 2 * SEGMENTS + 1
    for k in range(SEGMENTS):
        k2 = (k + 1) % SEGMENTS
        m.Faces.AddFace(k, k2, SEGMENTS + k2, SEGMENTS + k)
        m.Faces.AddFace(ca, k2, k)
        m.Faces.AddFace(cb, SEGMENTS + k, SEGMENTS + k2)
    m.Normals.ComputeNormals(); m.Compact()
    return m

stats = collections.Counter(); length = collections.Counter(); report = []
for ti, c in enumerate(positions, start=1):
    s0, s1 = hull_range(c); s0 -= END_OFFSET; s1 += END_OFFSET
    span = s1 - s0
    n = max(2, 2 * round(span / PANEL / 2))
    xs = np.linspace(s0, s1, n + 1)
    zb, zt = BOTTOM_CHORD_Z, BOTTOM_CHORD_Z + DEPTH
    members = [("TopChord", pt(s0, c, zt), pt(s1, c, zt), CHORD_D, L_chord),
               ("BottomChord", pt(s0, c, zb), pt(s1, c, zb), CHORD_D, L_chord)]
    for i, x in enumerate(xs):
        members.append((f"Vertical_{i:02d}", pt(x, c, zb), pt(x, c, zt), WEB_D, L_web))
    for i in range(n):
        if i < n // 2:   # left half: top at the support side, bottom toward midspan
            members.append((f"Diagonal_{i:02d}", pt(xs[i], c, zt), pt(xs[i + 1], c, zb), WEB_D, L_web))
        else:            # right half: mirrored
            members.append((f"Diagonal_{i:02d}", pt(xs[i], c, zb), pt(xs[i + 1], c, zt), WEB_D, L_web))
    g = r.Group(); g.Name = f"RT{ti}"; f.Groups.Add(g); gi = f.Groups[len(f.Groups) - 1].Index
    for name, a, b, dia, layer in members:
        Lm = float(np.linalg.norm(b - a))
        for is_cl in (False, True):
            at = r.ObjectAttributes()
            at.Name = f"RT{ti}_{name}" + ("_CL" if is_cl else "")
            at.LayerIndex = L_cl if is_cl else layer
            at.AddToGroup(gi)
            for k, v in (("truss", f"RT{ti}"), ("member", name), ("length_m", f"{Lm:.3f}"), ("diameter_m", f"{dia:.3f}")):
                at.SetUserString(k, v)
            if is_cl:
                f.Objects.AddLine(r.Point3d(*map(float, a)), r.Point3d(*map(float, b)), at)
                stats["centerlines"] += 1
                continue
            at.MaterialSource = r.ObjectMaterialSource.MaterialFromObject
            at.MaterialIndex = M_steel
            e = r.Extrusion()
            ok = e.SetOuterProfile(r.Circle(r.Point3d(0, 0, 0), dia / 2).ToNurbsCurve(), True)
            ok &= e.SetPathAndUp(r.Point3d(*map(float, a)), r.Point3d(*map(float, b)), r.Vector3d(*map(float, np.eye(3)[REP_AX])))
            assert ok and e.IsValid and e.IsSolid, (name, ti)
            m = pipe_mesh(a, b, dia / 2); keep_alive.append((e, m))
            e.SetMesh(m, r.MeshType.Render)
            f.Objects.AddExtrusion(e, at)
            stats["chords" if layer == L_chord else "webs"] += 1
            length["chords" if layer == L_chord else "webs"] += Lm
    report.append(f"  RT{ti}: at {'xy'[REP_AX]} = {c:+.2f} m, span {span:.2f} m ({'xy'[SPAN_AX]} {s0:+.2f} to {s1:+.2f}), "
                  f"{n} panels of {span / n:.2f} m, {len(members)} members")

f.Write(OUT, 7)
clear_row = BOTTOM_CHORD_Z - CHORD_D / 2 - bowl_top
print(f"BOWL: {n_before} objects, plan {size[0]:.2f} x {size[1]:.2f} m, highest point (top-row tread) {bowl_top:.2f} m")
print(f"TRUSSES: {len(positions)} Pratt trusses spanning {'xy'[SPAN_AX]}, {SPACING:g} m apart, depth {DEPTH:g} m, "
      f"bottom chord {BOTTOM_CHORD_Z:g} m, top chord {BOTTOM_CHORD_Z + DEPTH:g} m")
print("\n".join(report))
print(f"MEMBERS: {stats['chords']} chords (dia {CHORD_D} m, {length['chords']:.0f} m total), "
      f"{stats['webs']} webs (dia {WEB_D} m, {length['webs']:.0f} m total), {stats['centerlines']} centerlines")
print(f"CLEARANCE: underside of bottom chord {BOTTOM_CHORD_Z - CHORD_D / 2:.2f} m above the court, "
      f"{clear_row:.2f} m above the top-row tread")
print(f"WROTE {OUT} (Rhino 7 format): {len(f.Objects)} objects, {len(f.Layers)} layers, {len(f.Groups)} groups")
sys.stdout.flush()
os._exit(0)   # skip interpreter teardown (see keep_alive)
