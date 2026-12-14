# Add long-span roof trusses over the bowl to a .3dm, as real Rhino geometry:
#   - arched chords are smooth NURBS pipes along true circular arcs (revolved surfaces; ends open: Rhino's Cap closes them)
#   - verticals and diagonals (and flat chords, if RISE_RATIO = 0) are capped round-pipe extrusions (closed solids)
#   - every pipe carries a render mesh so it shows at once
#   - every member also has its centreline (an arc or a line) on its own layer, for re-piping or analysis in Rhino
#   - each truss is a Rhino group (RT1, RT2 ...), so one click selects a whole truss
#   - user text on every member: truss, member, length_m, diameter_m
# Trusses are planar Pratt trusses (verticals + diagonals sloping down toward midspan) spanning the bowl's short
# plan direction and bearing at the bowl's back edge. Both chords arch: the top chord is the bottom chord's arc
# raised by DEPTH, so the verticals stay vertical and the depth is DEPTH everywhere.
#   python add_truss.py <in.3dm> <out.3dm>
import sys, os, math, collections
import numpy as np
import rhino3dm as r
from scipy.spatial import ConvexHull

# ---- settings (metres) ----
SPACING = 15.0          # between trusses, along the bowl's long plan direction
STRADDLE_CENTRE = True  # True: two trusses straddle centre court (pick points for a centre-hung board); False: one on the centre line
MIN_SPAN_FRACTION = 0.6 # leave out trusses shorter than this fraction of the widest span (the bowl ends)
BOTTOM_CHORD_Z = 33.0   # bottom chord centreline at the bearings (the top-row tread is at 28.52)
RISE_RATIO = 0.125      # arch rise at midspan / span (1/8); 0 = flat, parallel chords
DEPTH = 9.0             # chord centre to chord centre, measured vertically
PANEL = 6.5             # target panel length in plan; rounded to an even number of panels per truss
END_OFFSET = 0.0        # extend each end past the bowl's back edge
CHORD_D = 0.60          # chord pipe diameter
WEB_D = 0.35            # vertical and diagonal pipe diameter
SEGMENTS = 24           # sides of the render mesh around each pipe
ARC_STEP_DEG = 0.5      # render mesh rings along an arched chord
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
E_REP = np.eye(3)[REP_AX]                       # normal of every truss plane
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
k0 = 0.5 if STRADDLE_CENTRE else 0.0
cands = sorted({s * (k + k0) * SPACING for k in range(0, 40) for s in (-1, 1)})
cands = [c for c in cands if lo_r < c < hi_r and hull_range(c)]
widest = max(hull_range(c)[1] - hull_range(c)[0] for c in cands)
positions = [c for c in cands if hull_range(c)[1] - hull_range(c)[0] >= MIN_SPAN_FRACTION * widest]

def pt(s, rep, z):
    v = [0.0, 0.0, z]; v[SPAN_AX] = s; v[REP_AX] = rep
    return np.array(v)

def rot(v, k, t):      # rotate v about unit axis k by angle t (Rodrigues)
    return v * math.cos(t) + np.cross(k, v) * math.sin(t) + k * np.dot(k, v) * (1 - math.cos(t))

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

def tube_mesh(path, rad, caps):
    """render mesh of a round pipe along a polyline path lying in a truss plane"""
    path = [np.asarray(p, float) for p in path]
    m = r.Mesh()
    for i, p in enumerate(path):
        t = path[min(i + 1, len(path) - 1)] - path[max(i - 1, 0)]; t /= np.linalg.norm(t)
        u = np.cross(t, E_REP); u /= np.linalg.norm(u); v = np.cross(t, u)
        for k in range(SEGMENTS):
            a = 2 * math.pi * k / SEGMENTS
            m.Vertices.Add(*map(float, p + rad * (math.cos(a) * u + math.sin(a) * v)))
    for i in range(len(path) - 1):
        for k in range(SEGMENTS):
            k2 = (k + 1) % SEGMENTS
            m.Faces.AddFace(i * SEGMENTS + k, i * SEGMENTS + k2, (i + 1) * SEGMENTS + k2, (i + 1) * SEGMENTS + k)
    if caps:
        last = (len(path) - 1) * SEGMENTS
        ca = len(m.Vertices); m.Vertices.Add(*map(float, path[0]))
        cb = len(m.Vertices); m.Vertices.Add(*map(float, path[-1]))
        for k in range(SEGMENTS):
            k2 = (k + 1) % SEGMENTS
            m.Faces.AddFace(ca, k2, k)
            m.Faces.AddFace(cb, last + k, last + k2)
    m.Normals.ComputeNormals(); m.Compact()
    return m

def straight_pipe(a, b, dia):
    e = r.Extrusion()
    ok = e.SetOuterProfile(r.Circle(r.Point3d(0, 0, 0), dia / 2).ToNurbsCurve(), True)
    ok &= e.SetPathAndUp(r.Point3d(*map(float, a)), r.Point3d(*map(float, b)), r.Vector3d(*map(float, E_REP)))
    assert ok and e.IsValid and e.IsSolid
    m = tube_mesh([a, b], dia / 2, caps=True); keep_alive.append((e, m))
    e.SetMesh(m, r.MeshType.Render)
    return e, r.LineCurve(r.Point3d(*map(float, a)), r.Point3d(*map(float, b))), float(np.linalg.norm(b - a))

class Arch:
    """circular arc through (s0, z_end), (s1, z_end) with rise h, in the truss plane at rep = c"""
    def __init__(self, s0, s1, c, z_end, h):
        self.a = (s1 - s0) / 2; self.sm = (s0 + s1) / 2; self.c = c; self.z_end = z_end; self.h = h
        self.R = (self.a ** 2 + h ** 2) / (2 * h)
        self.C = pt(self.sm, c, z_end + h - self.R)
        self.th = 2 * math.asin(self.a / self.R)
        self.P0, self.P1 = pt(s0, c, z_end), pt(s1, c, z_end)
        self.k = E_REP if np.allclose(rot(self.P0 - self.C, E_REP, self.th), self.P1 - self.C, atol=1e-6) else -E_REP
        assert np.allclose(rot(self.P0 - self.C, self.k, self.th), self.P1 - self.C, atol=1e-6)
    def z(self, s):
        return self.C[2] + math.sqrt(self.R ** 2 - (s - self.sm) ** 2)
    def raised(self, dz):
        return Arch(self.sm - self.a, self.sm + self.a, self.c, self.z_end + dz, self.h)
    def pipe(self, dia):
        t0 = np.cross(self.k, self.P0 - self.C); t0 /= np.linalg.norm(t0)
        prof = r.Circle(r.Point3d(0, 0, 0), dia / 2).ToNurbsCurve()
        assert prof.Transform(r.Transform.PlaneToPlane(r.Plane.WorldXY(), r.Plane(r.Point3d(*map(float, self.P0)), r.Vector3d(*map(float, t0)))))
        axis = r.Line(r.Point3d(*map(float, self.C)), r.Point3d(*map(float, self.C + self.k)))
        b = r.Brep.CreateFromRevSurface(r.RevSurface.Create(prof, axis, 0.0, self.th), False, False)
        assert b.IsValid and len(b.Faces) == 1
        n = max(8, int(math.ceil(math.degrees(self.th) / ARC_STEP_DEG)))
        path = [self.C + rot(self.P0 - self.C, self.k, t) for t in np.linspace(0, self.th, n + 1)]
        m = tube_mesh(path, dia / 2, caps=False); keep_alive.append((b, m))
        b.Faces[0].SetMesh(m, r.MeshType.Render)
        apex = pt(self.sm, self.c, self.z_end + self.h)
        cl = r.ArcCurve.CreateFromArc(r.Arc(*(r.Point3d(*map(float, p)) for p in (self.P0, apex, self.P1))))
        return b, cl, self.R * self.th

stats = collections.Counter(); length = collections.Counter(); report = []
for ti, c in enumerate(positions, start=1):
    s0, s1 = hull_range(c); s0 -= END_OFFSET; s1 += END_OFFSET
    span = s1 - s0; rise = RISE_RATIO * span
    n = max(2, 2 * round(span / PANEL / 2))
    xs = np.linspace(s0, s1, n + 1)
    if rise > 0:
        bot = Arch(s0, s1, c, BOTTOM_CHORD_Z, rise); top = bot.raised(DEPTH)
        zb = [bot.z(x) for x in xs]
        chords = [("TopChord", top), ("BottomChord", bot)]
    else:
        zb = [BOTTOM_CHORD_Z] * len(xs)
        chords = [("TopChord", (pt(s0, c, BOTTOM_CHORD_Z + DEPTH), pt(s1, c, BOTTOM_CHORD_Z + DEPTH))),
                  ("BottomChord", (pt(s0, c, BOTTOM_CHORD_Z), pt(s1, c, BOTTOM_CHORD_Z)))]
    B = [pt(x, c, z) for x, z in zip(xs, zb)]
    T = [pt(x, c, z + DEPTH) for x, z in zip(xs, zb)]
    members = [(name, geo, CHORD_D, L_chord) for name, geo in chords]
    members += [(f"Vertical_{i:02d}", (B[i], T[i]), WEB_D, L_web) for i in range(n + 1)]
    for i in range(n):   # Pratt: left half from the top at the support side down toward midspan, right half mirrored
        members.append((f"Diagonal_{i:02d}", (T[i], B[i + 1]) if i < n // 2 else (B[i], T[i + 1]), WEB_D, L_web))
    g = r.Group(); g.Name = f"RT{ti}"; f.Groups.Add(g); gi = f.Groups[len(f.Groups) - 1].Index
    for name, geo, dia, layer in members:
        solid, cl, Lm = geo.pipe(dia) if isinstance(geo, Arch) else straight_pipe(geo[0], geo[1], dia)
        for is_cl in (False, True):
            at = r.ObjectAttributes()
            at.Name = f"RT{ti}_{name}" + ("_CL" if is_cl else "")
            at.LayerIndex = L_cl if is_cl else layer
            at.AddToGroup(gi)
            for k, v in (("truss", f"RT{ti}"), ("member", name), ("length_m", f"{Lm:.3f}"), ("diameter_m", f"{dia:.3f}")):
                at.SetUserString(k, v)
            if is_cl:
                f.Objects.AddCurve(cl, at); stats["centerlines"] += 1
                continue
            at.MaterialSource = r.ObjectMaterialSource.MaterialFromObject
            at.MaterialIndex = M_steel
            (f.Objects.AddBrep if isinstance(solid, r.Brep) else f.Objects.AddExtrusion)(solid, at)
            kind = "chords" if layer == L_chord else "webs"
            stats[kind] += 1; length[kind] += Lm
    report.append(f"  RT{ti}: at {'xy'[REP_AX]} = {c:+.2f} m, span {span:.2f} m ({'xy'[SPAN_AX]} {s0:+.2f} to {s1:+.2f}), "
                  f"rise {rise:.2f} m: bottom chord {BOTTOM_CHORD_Z:.2f} -> {BOTTOM_CHORD_Z + rise:.2f} m, "
                  f"top chord apex {BOTTOM_CHORD_Z + rise + DEPTH:.2f} m, {n} panels of {span / n:.2f} m, {len(members)} members")

f.Write(OUT, 7)
clear_row = BOTTOM_CHORD_Z - CHORD_D / 2 - bowl_top
shape = f"arched (rise = span x {RISE_RATIO:g})" if RISE_RATIO > 0 else "flat"
print(f"BOWL: {n_before} objects, plan {size[0]:.2f} x {size[1]:.2f} m, highest point (top-row tread) {bowl_top:.2f} m")
print(f"TRUSSES: {len(positions)} {shape} Pratt trusses spanning {'xy'[SPAN_AX]}, {SPACING:g} m apart, depth {DEPTH:g} m")
print("\n".join(report))
print(f"MEMBERS: {stats['chords']} chords (dia {CHORD_D} m, {length['chords']:.0f} m total), "
      f"{stats['webs']} webs (dia {WEB_D} m, {length['webs']:.0f} m total), {stats['centerlines']} centerlines")
print(f"CLEARANCE at the bearings (the lowest points): underside of bottom chord about {BOTTOM_CHORD_Z - CHORD_D / 2:.2f} m "
      f"above the court, {clear_row:.2f} m above the top-row tread")
print(f"WROTE {OUT} (Rhino 7 format): {len(f.Objects)} objects, {len(f.Layers)} layers, {len(f.Groups)} groups")
sys.stdout.flush()
os._exit(0)   # skip interpreter teardown (see keep_alive)
