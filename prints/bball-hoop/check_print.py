# blender -b bball_hoop_print_5in.blend --python hoop_check.py -- <out_prefix>
# Builder's own check of the hoop print (all units mm): wall thickness, overhangs, balance,
# accuracy against Original_scaled, and Workbench renders (print vs original, thickness map, overhang map).
import sys, math, collections
import numpy as np
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from scipy.spatial import ConvexHull, Delaunay

out = sys.argv[sys.argv.index("--") + 1:][0]
P = bpy.data.objects["Hoop_print"]; O = bpy.data.objects["Original_scaled"]
print("MATRICES identity:", P.matrix_world.is_identity, O.matrix_world.is_identity)

def arrays(ob):
    me = ob.data
    V = np.empty(len(me.vertices) * 3); me.vertices.foreach_get("co", V); V = V.reshape(-1, 3)
    me.calc_loop_triangles()
    T = np.empty(len(me.loop_triangles) * 3, dtype=np.int64); me.loop_triangles.foreach_get("vertices", T)
    TP = np.empty(len(me.loop_triangles), dtype=np.int64); me.loop_triangles.foreach_get("polygon_index", TP)
    MI = np.empty(len(me.polygons), dtype=np.int64); me.polygons.foreach_get("material_index", MI)
    return V, T.reshape(-1, 3), MI[TP]

V, T, _ = arrays(P)
A = V[T]; cen = A.mean(1); nrm = np.cross(A[:, 1] - A[:, 0], A[:, 2] - A[:, 0])
area = np.linalg.norm(nrm, axis=1) / 2; nrm = nrm / np.maximum(2 * area, 1e-12)[:, None]
VO, TO, MO = arrays(O)
names = [m.name if m else "?" for m in O.data.materials]
part = lambda i: names[MO[i]].split(".")[0]
keep = np.array([not names[m].startswith("Net") for m in MO])
bvhP = BVHTree.FromPolygons(V.tolist(), T.tolist())
bvhO = BVHTree.FromPolygons(VO.tolist(), TO.tolist())            # all, for naming
TOk = TO[keep]; idxOk = np.nonzero(keep)[0]
bvhOk = BVHTree.FromPolygons(VO.tolist(), TOk.tolist())          # without the net, for accuracy
name_at = lambda p: part(bvhO.find_nearest(Vector(p))[2])

def clusters(pts, w, cell=3.0, top=10):
    g = collections.defaultdict(lambda: [0.0, np.zeros(3), 0])
    for p, a in zip(pts, w):
        k = tuple(np.floor(p / cell).astype(int)); g[k][0] += a; g[k][1] += p * a; g[k][2] += 1
    # merge neighbouring cells once (simple), then rank
    items = sorted(g.values(), key=lambda t: -t[0])[:top]
    return [(round(t[0], 2), np.round(t[1] / max(t[0], 1e-9), 1)) for t in items]

# ---- size and placement
lo, hi = V.min(0), V.max(0)
mo = VO[TOk.ravel()]; olo, ohi = mo.min(0), mo.max(0)
print("SIZE print   mm", np.round(hi - lo, 2), "min", np.round(lo, 2), f"height {hi[2]-lo[2]:.2f} mm = {(hi[2]-lo[2])/25.4:.3f} in")
print("SIZE original mm (no net)", np.round(ohi - olo, 2), "min", np.round(olo, 2))

# ---- wall thickness (ray inward along -normal)
thick = np.full(len(T), 99.0)
for i in range(len(T)):
    c = Vector(cen[i]); n = Vector(nrm[i])
    hit = bvhP.ray_cast(c - n * 1e-3, -n, 40.0)
    if hit[0] is not None:
        thick[i] = hit[3] + 1e-3
bins = [(0, .4, "<0.40"), (.4, .6, "0.40-0.60"), (.6, .8, "0.60-0.80"), (.8, 1.0, "0.80-1.0"), (1.0, 2.0, "1.0-2.0"), (2.0, 1e9, ">2.0")]
tot = area.sum()
print("THICKNESS by surface area:", ", ".join(f"{lab} {area[(thick>=a)&(thick<b)].sum()/tot*100:.2f}%" for a, b, lab in bins))
thin = thick < 0.6
print(f"THIN <0.6 mm: {area[thin].sum():.2f} mm2 of {tot:.0f} mm2; <0.4 mm: {area[thick<0.4].sum():.2f} mm2")
for a, c in clusters(cen[thin], area[thin], cell=2.0):
    print("   thin spot", a, "mm2 at", c, "->", name_at(c), " min t in cell %.2f" % thick[thin][np.argmin(np.linalg.norm(cen[thin] - c, axis=1))])

# ---- overhangs (downward faces steeper than 45 deg from vertical, off the bed)
oh = (nrm[:, 2] < -math.cos(math.radians(45))) & (cen[:, 2] > 0.3)
byname = collections.Counter()
sub = np.nonzero(oh)[0]
for i in sub[:: max(1, len(sub) // 20000)]:
    byname[name_at(cen[i])] += area[i] * max(1, len(sub) // 20000)
print(f"OVERHANG >45deg: {area[oh].sum():.0f} mm2 ({area[oh].sum()/tot*100:.1f}% of surface); by part:",
      ", ".join(f"{k} {v:.0f}" for k, v in byname.most_common()))
for a, c in clusters(cen[oh], area[oh], cell=6.0, top=8):
    print("   overhang", a, "mm2 at", c, "->", name_at(c))

# ---- bed contact, footprint, centre of mass
bed = (nrm[:, 2] < -0.99) & (cen[:, 2] < lo[2] + 0.05)
print(f"BED contact area {area[bed].sum():.0f} mm2; lowest z {lo[2]:.3f}")
a, b, c = A[:, 0], A[:, 1], A[:, 2]
vol6 = np.einsum("ij,ij->i", a, np.cross(b, c)); vol = vol6.sum() / 6
com = (vol6[:, None] * (a + b + c)).sum(0) / 4 / vol6.sum()
foot = V[V[:, 2] < lo[2] + 0.15][:, :2]
hull = ConvexHull(foot); hp = foot[hull.vertices]
inside = Delaunay(hp).find_simplex(com[:2]) >= 0
print(f"VOLUME {vol/1000:.2f} cm3 (~{vol/1000*1.24:.1f} g PLA solid); COM {np.round(com,1)}; footprint x {hp[:,0].min():.1f}..{hp[:,0].max():.1f} y {hp[:,1].min():.1f}..{hp[:,1].max():.1f}; COM over footprint: {inside}")

# ---- accuracy: print surface -> original surface, and original -> print
dP = np.array([(Vector(p) - bvhOk.find_nearest(Vector(p))[0]).length for p in V[:: max(1, len(V) // 150000)]])
print("ACC print->original (mm) p50 %.3f p90 %.3f p99 %.3f max %.3f; >1 mm: %.3f%%" % (*np.percentile(dP, [50, 90, 99]), dP.max(), (dP > 1).mean() * 100))
Vs = V[:: max(1, len(V) // 150000)]
far = Vs[dP > 1.0]
for a_, c_ in clusters(far, np.ones(len(far)), cell=3.0, top=6):
    print("   extra material (pts)", int(a_), "at", c_, "->", name_at(c_))
# original sample points: vertices + triangle centres, without the net
OP = np.concatenate([VO[np.unique(TOk.ravel())], VO[TOk].mean(1)])
miss = []
dd = []
for p in OP:
    q, n_, _, d = bvhP.find_nearest(Vector(p))
    outside = (Vector(p) - q).dot(n_) > 0
    dd.append(d if outside else 0.0)
    if outside and d > 0.6:
        miss.append(p)
dd = np.array(dd)
print("ACC original->print, outside the print (mm) p50 %.3f p90 %.3f p99 %.3f max %.3f; points >0.6 mm outside: %d of %d" %
      (*np.percentile(dd, [50, 90, 99]), dd.max(), len(miss), len(OP)))
for a_, c_ in clusters(np.array(miss) if miss else np.zeros((0, 3)), np.ones(len(miss)), cell=3.0, top=8):
    print("   missing (pts)", int(a_), "at", c_, "->", name_at(c_))

# ---- per-part bounding boxes, original vs print (print vertices assigned to the nearest original part)
pn = np.array([name_at(p) for p in Vs])
pnO = np.array([part(i) for i in idxOk])
for nm in sorted(set(pn)):
    sel = Vs[pn == nm]
    om = pnO == nm
    ov = VO[TOk[om].ravel()] if om.any() else None
    s1 = np.round(sel.max(0) - sel.min(0), 1)
    s0 = np.round(ov.max(0) - ov.min(0), 1) if ov is not None else None
    print(f"PART {nm:12s} print size {s1} original size {s0}")

# ---- kept part (the base, material Metal_Dark.003): signed deviation of the print surface from the original,
# away from the bed (z > 0.6) and away from other parts (> 1 mm from any other original surface)
base_m = [i for i, n_ in enumerate(names) if n_ == "Metal_Dark.003"]
if base_m:
    bsel = np.isin(MO, base_m)
    bvhB = BVHTree.FromPolygons(VO.tolist(), TO[bsel].tolist())
    bvhNB = BVHTree.FromPolygons(VO.tolist(), TO[~bsel & keep].tolist())
    sdv = []
    for p_ in V[(V[:, 2] > 0.6)]:
        q, n_, _, d_ = bvhB.find_nearest(Vector(p_), 1.0)
        if q is None:
            continue
        if bvhNB.find_nearest(Vector(p_), 1.0)[0] is not None:
            continue
        sdv.append(d_ if (Vector(p_) - q).dot(n_) > 0 else -d_)
    sdv = np.array(sdv)
    print("KEPT base: %d print vertices; signed deviation from the original (mm) p1 %.3f p5 %.3f p50 %.3f p95 %.3f p99 %.3f max |%.3f|; over 0.12: %.2f%%" %
          (len(sdv), *np.percentile(sdv, [1, 5, 50, 95, 99]), np.abs(sdv).max(), (np.abs(sdv) > 0.12).mean() * 100))

# ---------------- renders
s = bpy.context.scene
s.render.engine = 'BLENDER_WORKBENCH'
sh = s.display.shading; sh.light = 'STUDIO'; sh.color_type = 'MATERIAL'
sh.show_shadows = False; sh.show_cavity = True; sh.cavity_type = 'BOTH'
s.render.resolution_x, s.render.resolution_y = 1600, 1100
for coll in bpy.data.collections:
    coll.hide_render = False
def unexclude(lc):
    lc.exclude = False
    for ch in lc.children: unexclude(ch)
unexclude(bpy.context.view_layer.layer_collection)
O.hide_render = False; O.hide_viewport = False; O.hide_set(False)
pm = bpy.data.materials.get("Print") or bpy.data.materials.new("Print")
pm.diffuse_color = (0.80, 0.80, 0.78, 1)
cd = bpy.data.cameras.new("C"); cd.clip_start = 0.5; cd.clip_end = 5000
cam = bpy.data.objects.new("C", cd); s.collection.objects.link(cam); s.camera = cam
C = (lo + hi) / 2; D = float(np.linalg.norm(hi - lo))
def shoot(name, loc, target, lens=None, ortho=None):
    cam.location = Vector(loc)
    d = (Vector(target) - cam.location).normalized()
    cam.rotation_euler = d.to_track_quat('-Z', 'Y').to_euler()
    if ortho: cd.type = 'ORTHO'; cd.ortho_scale = ortho
    else: cd.type = 'PERSP'; cd.lens = lens
    s.render.filepath = f"{out}_{name}.png"; bpy.ops.render.render(write_still=True); print("WROTE", s.render.filepath)
def show(print_on, orig_on, orig_offset=(0, 0, 0), extra=None):
    P.hide_render = not print_on; O.hide_render = not orig_on; O.location = orig_offset
    for ob in bpy.data.objects:
        if ob.name.startswith("Map_"): ob.hide_render = ob is not extra

# 1. print alone, front three-quarter and back three-quarter
show(True, False)
shoot("print_front34", C + Vector((1.1, 1.3, 0.55)) * D * 0.95, C, lens=50)
shoot("print_back34", C + Vector((-1.2, -1.1, 0.6)) * D * 0.95, C, lens=50)
# 2. print (left) vs original (right), same scale: side view and front view
w = hi - lo
show(True, True, (0, w[1] + 25, 0)); shoot("compare_side", (C[0] + 500, C[1] + (w[1] + 25) / 2, C[2]), (C[0], C[1] + (w[1] + 25) / 2, C[2]), ortho=2 * w[1] + 45)
show(True, True, (-(w[0] + 20), 0, 0)); shoot("compare_front", (C[0] - (w[0] + 20) / 2, C[1] + 500, C[2]), (C[0] - (w[0] + 20) / 2, C[1], C[2]), ortho=max(2 * w[0] + 40, w[2] * 1.15) * 1.45)
# 3. close-ups of the rim / backboard / shot clock: print and original from the same camera
rim = cen[np.argmax(cen[:, 1])]  # front-most point ~ rim
tgt = Vector((C[0], hi[1] - 18, 80.0))
show(True, False); shoot("closeup_print", tgt + Vector((38, 34, 14)), tgt, lens=50)
show(False, True); shoot("closeup_original", tgt + Vector((38, 34, 14)), tgt, lens=50)

# 4. thickness map and overhang map on copies of the print
def map_object(name, cls, colours):
    me = P.data.copy(); me.name = name
    me.materials.clear()
    for nm_, col in colours:
        m = bpy.data.materials.new(nm_); m.diffuse_color = col; me.materials.append(m)
    me.calc_loop_triangles()
    TP = np.empty(len(me.loop_triangles), dtype=np.int64); me.loop_triangles.foreach_get("polygon_index", TP)
    mi = np.zeros(len(me.polygons), dtype=np.int64); mi[TP] = cls
    me.polygons.foreach_set("material_index", mi); me.update()
    ob = bpy.data.objects.new(name, me); s.collection.objects.link(ob); return ob
tcls = np.where(thick < 0.4, 2, np.where(thick < 0.6, 1, 0))
mt = map_object("Map_thickness", tcls, [("fine", (0.8, 0.8, 0.78, 1)), ("t0406", (1.0, 0.55, 0.05, 1)), ("t04", (0.9, 0.05, 0.05, 1))])
P.hide_render = True
show(False, False, extra=mt)
shoot("thickness_front34", C + Vector((1.1, 1.3, 0.55)) * D * 0.95, C, lens=50)
shoot("thickness_back34", C + Vector((-1.2, -1.1, 0.6)) * D * 0.95, C, lens=50)
ocls = np.where(oh, 1, 0)
mo_ = map_object("Map_overhang", ocls, [("ok", (0.8, 0.8, 0.78, 1)), ("overhang", (0.15, 0.35, 0.95, 1))])
show(False, False, extra=mo_)
shoot("overhang_below", C + Vector((1.0, 1.2, -0.45)) * D * 0.95, C, lens=50)
print("CHECK_DONE")
