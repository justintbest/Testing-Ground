# One basketball hoop from "BBall Hoop.blend" -> a single closed, printable solid, HEIGHT_MM tall.
# Run (cloud, arena-print-cloud's env.sh; needs scipy + scikit-image in the cloud venv):
#   blender -b "BBall Hoop.blend" --python build_print.py -- <out.blend> <out.stl> [height_mm]
#
# The Rhino meshes are not print-ready: most parts are open surfaces, some are non-manifold, and at 1:39 the rim,
# brackets and backboard glass are only 0.4-0.6 mm. So the print is rebuilt as a field on a voxel grid, and every
# surface in it is placed to sub-voxel accuracy (no voxel steps):
#   - kept parts (closed and at least THIN_MM thick; in practice the base) keep their exact surface: each voxel near
#     them gets its signed distance to the plane of the nearest triangle;
#   - thin or open parts are thickened to at least MIN_WALL_MM: a smooth offset surface exactly MIN_WALL_MM / 2 out
#     from the original surface (true distances from a KD-tree);
#   - enclosed voids and sealed hollows are filled, loose crumbs are dropped;
#   - the base underside is made flat on the bed, at its lowest point (the model's is tilted by ~1 cm, 0.3 mm here);
#   - the surface is extracted and decimated, then fitted to exactly HEIGHT_MM with one uniform scale (thickening
#     adds a little at the very top).
# The net is left out: its strands come out 0.07-0.12 mm thick, far below what a 0.4 mm nozzle can print.
import sys, math, time, collections
import numpy as np
import bpy, bmesh
from mathutils import Vector
from scipy import ndimage
from scipy.spatial import cKDTree
from skimage import measure

argv = sys.argv[sys.argv.index("--") + 1:]
OUT_BLEND, OUT_STL = argv[0], argv[1]
HEIGHT_MM = float(argv[2]) if len(argv) > 2 else 127.0   # 5 in

KEEP_SIDE = -1             # which hoop: -1 = the one at -Y, +1 = the one at +Y
VOXEL_MM = 0.12            # grid size; well below the 0.4 mm nozzle and typical 0.1-0.2 mm layers
THIN_MM = 1.5              # parts thinner than this (smallest bbox side), or not closed, get thickened
                           # (1.5, not 1.0: the 1.13 mm yoke plate has a 0.51 mm notch, the shot-clock pole is 1.0 mm)
MIN_WALL_MM = 0.72         # thickened parts end up at least this thick (>= 0.70 mm after the final height fit)
SAMPLE_MM = 0.07           # spacing of the surface samples the thickening distances are measured to
DROP_MATERIALS = ("Net",)  # material-name prefixes left out
MIN_SHELL_MM3 = 0.5        # loose pieces smaller than this are dropped and reported
TARGET_TRIS = 600_000      # decimate the extracted surface to about this many triangles
FLAT_MM = 0.5              # the model's base underside tilts by ~0.3 mm: columns within this of the bed are filled down

t0 = time.time()
def log(*a):
    print(*a, f"[{time.time() - t0:.0f}s]", flush=True)

# ---- 1. take one hoop, leave out the net, split into connected parts ----
src = [o for o in bpy.data.objects if o.type == 'MESH']
assert len(src) == 1, [o.name for o in src]
src = src[0]; me = src.data
ref_mesh = me.copy(); src_world = src.matrix_world.copy(); ref_mats = list(me.materials)
bm = bmesh.new(); bm.from_mesh(me); bm.transform(src.matrix_world)
drop = [f for f in bm.faces if (f.calc_center_median().y > 0) == (KEEP_SIDE < 0)
        or me.materials[f.material_index].name.startswith(DROP_MATERIALS)]
dropped_net = sum(1 for f in drop if me.materials[f.material_index].name.startswith(DROP_MATERIALS)
                  and (f.calc_center_median().y > 0) != (KEEP_SIDE < 0))
bmesh.ops.delete(bm, geom=drop, context='FACES')
bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context='VERTS')
bmesh.ops.triangulate(bm, faces=bm.faces[:])
bm.verts.ensure_lookup_table(); bm.faces.ensure_lookup_table()

P = np.array([v.co[:] for v in bm.verts], dtype=np.float64)
H_M = P[:, 2].max() - P[:, 2].min()
K = HEIGHT_MM / H_M                                   # metres -> print millimetres
ORIGIN = np.array([(P[:, 0].min() + P[:, 0].max()) / 2, (P[:, 1].min() + P[:, 1].max()) / 2, P[:, 2].min()])
P = (P - ORIGIN) * K                                  # centred in x/y, standing on z = 0, in mm
log(f"HOOP real height {H_M:.3f} m -> {HEIGHT_MM} mm, scale 1:{1000 / K:.1f}; net faces left out {dropped_net}")

seen = np.zeros(len(bm.faces), bool); parts = []
for f0 in bm.faces:
    if seen[f0.index]:
        continue
    stack = [f0]; comp = []; seen[f0.index] = True
    while stack:
        f = stack.pop(); comp.append(f)
        for e in f.edges:
            for g in e.link_faces:
                if not seen[g.index]:
                    seen[g.index] = True; stack.append(g)
    parts.append(comp)

exact_tris, thick_tris = [], []
n_exact = n_thick = 0
for comp in parts:
    es = {e for f in comp for e in f.edges}
    closed = all(len(e.link_faces) == 2 for e in es)
    tri = np.array([[v.index for v in f.verts] for f in comp])
    pts = P[np.unique(tri)]
    thin = (pts.max(0) - pts.min(0)).min()
    if closed and thin >= THIN_MM:
        exact_tris.append(tri); n_exact += 1
    else:
        thick_tris.append(tri); n_thick += 1
log(f"PARTS {len(parts)}: kept as is {n_exact}, thickened to >= {MIN_WALL_MM} mm {n_thick}")
bm.free()

# ---- 2. voxelise ----
h = VOXEL_MM
R = MIN_WALL_MM / 2                                   # offset of thin parts, mm
pad = int(math.ceil(R / h)) + 6
lo = P.min(0) - pad * h
shape = tuple(int(math.ceil(s_)) for s_ in (P.max(0) - lo) / h + pad)
NX, NY, NZ = shape
log(f"GRID {shape} = {np.prod(shape) / 1e6:.0f}M voxels at {h} mm")

def surface_samples(tri_list, step):
    """Points on the triangles, at most `step` apart (barycentric grid per triangle)."""
    if not tri_list:
        return np.zeros((0, 3))
    T = P[np.concatenate(tri_list)]                      # (n, 3, 3)
    e = np.linalg.norm(T[:, [1, 2, 0]] - T, axis=2).max(1)
    n_sub = np.maximum(1, np.ceil(e / step).astype(int))
    out = []
    for n in np.unique(n_sub):
        Tn = T[n_sub == n]
        i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
        m = (i + j) <= n
        a = (i[m] / n)[:, None]; b = (j[m] / n)[:, None]
        for c0 in range(0, len(Tn), 20000):
            C = Tn[c0:c0 + 20000]
            out.append((C[:, None, 0] * (1 - a - b)[None] + C[:, None, 1] * a[None] + C[:, None, 2] * b[None]).reshape(-1, 3))
    return np.concatenate(out)

def surface_samples_tid(T, step):
    """Like surface_samples for one array of triangles (n, 3, 3), also returning each point's triangle index."""
    e = np.linalg.norm(T[:, [1, 2, 0]] - T, axis=2).max(1)
    n_sub = np.maximum(1, np.ceil(e / step).astype(int))
    out, ids = [], []
    for n in np.unique(n_sub):
        sel = np.nonzero(n_sub == n)[0]
        i, j = np.meshgrid(np.arange(n + 1), np.arange(n + 1), indexing="ij")
        m = (i + j) <= n
        a = (i[m] / n)[:, None]; b = (j[m] / n)[:, None]
        for c0 in range(0, len(sel), 20000):
            C = T[sel[c0:c0 + 20000]]
            out.append((C[:, None, 0] * (1 - a - b)[None] + C[:, None, 1] * a[None] + C[:, None, 2] * b[None]).reshape(-1, 3))
            ids.append(np.repeat(sel[c0:c0 + 20000], len(a)))
    return np.concatenate(out), np.concatenate(ids)

def winding(points, T):
    """Generalised winding number of a closed, consistently oriented triangle mesh T (m, 3, 3) at the points:
    about +-1 inside, 0 outside (Van Oosterom-Strackee solid angles)."""
    w = np.zeros(len(points))
    for c0 in range(0, len(points), 64):
        p_ = points[c0:c0 + 64][:, None, :]
        a, b, c = T[None, :, 0] - p_, T[None, :, 1] - p_, T[None, :, 2] - p_
        la, lb, lc = (np.linalg.norm(v, axis=2) for v in (a, b, c))
        det = np.einsum("kmi,kmi->km", a, np.cross(b, c))
        div = la * lb * lc + np.einsum("kmi,kmi->km", a, b) * lc + np.einsum("kmi,kmi->km", a, c) * lb \
            + np.einsum("kmi,kmi->km", b, c) * la
        w[c0:c0 + 64] = 2 * np.arctan2(det, div).sum(1)
    return w / (4 * np.pi)

def flat_ids(pts):
    v = np.floor((pts - lo) / h).astype(np.int64)
    return (v[:, 0] * NY + v[:, 1]) * NZ + v[:, 2]

B = np.zeros(shape, bool); Bf = B.reshape(-1)
# kept parts: their surface voxels for the topology steps (fill_holes fills them below), plus, for every voxel in a
# band around them, the signed distance to the plane of the nearest triangle (sub-voxel surface, no voxel steps)
g1 = np.arange(-1, 2)
off27 = np.stack(np.meshgrid(g1, g1, g1, indexing="ij"), -1).reshape(-1, 3)
off27f = (off27[:, 0] * NY + off27[:, 1]) * NZ + off27[:, 2]
ex_ids, ex_band, ex_ramp = [], [], []
n_flipped = n_badorient = n_amb = 0
for tri in exact_tris:
    T = P[tri]
    nrm = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1), 1e-12)[:, None]
    if np.einsum("ij,ij->i", T[:, 0], np.cross(T[:, 1], T[:, 2])).sum() < 0:   # inward-facing part: flip
        nrm = -nrm; n_flipped += 1
    E = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]).tolist()
    es = set(map(tuple, E)); n_badorient += sum(1 for a_, b_ in E if (b_, a_) not in es)
    pts, tid = surface_samples_tid(T, h / 3)
    sv = np.unique(flat_ids(pts))
    band = np.unique((sv[:, None] + off27f[None]).ravel())
    c = np.stack(np.unravel_index(band, shape), 1) * h + lo + h / 2
    _, nn = cKDTree(pts).query(c, k=8, workers=-1)
    t = tid[nn]                                                               # (n, 8) nearby triangles
    sdk = np.einsum("nki,nki->nk", c[:, None, :] - T[t, 0], nrm[t])          # + outside, - inside, per triangle
    sd = sdk[:, 0].copy()                                                     # plane of the nearest triangle
    # near a sharp edge the nearest samples can belong to the wrong face; where nearby planes disagree on the
    # side, decide inside/outside exactly (winding number) and use the closest plane for the distance
    amb = (sdk.min(1) < 0) & (sdk.max(1) > 0)
    if amb.any():
        inside_ = np.abs(winding(c[amb], T)) > 0.5
        mag = np.abs(sdk[amb]).min(1)
        sd[amb] = np.where(inside_, -mag, mag)
    n_amb += int(amb.sum())
    ex_ids.append(sv); ex_band.append(band); ex_ramp.append(np.clip(0.5 - sd / h, 0, 1).astype(np.float32))
    del pts, tid, c, nn, t, sdk, sd, amb
ex = np.unique(np.concatenate(ex_ids)) if ex_ids else np.zeros(0, np.int64)
Bf[ex] = True
log(f"EXACT kept parts {len(exact_tris)}: {len(ex)} surface voxels, {sum(len(b) for b in ex_band)} band voxels; "
    f"normals flipped on {n_flipped}; edges with inconsistent orientation {n_badorient}; "
    f"{n_amb} near sharp edges settled by winding number")

# thin parts: true distance from every nearby voxel centre to the original surface
S = surface_samples(thick_tris, SAMPLE_MM)
S_vox = flat_ids(S)
sv = np.unique(S_vox)
reach = (R + h / 2) / h + math.sqrt(3) / 2 + 0.01     # voxels: covers every centre closer than R + h/2
g = np.arange(-int(reach) - 1, int(reach) + 2)
off = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1).reshape(-1, 3)
off = off[(off ** 2).sum(1) <= reach ** 2]
off_flat = (off[:, 0] * NY + off[:, 1]) * NZ + off[:, 2]
cand = np.zeros(B.size, bool)
for c0 in range(0, len(sv), 20000):
    cand[(sv[c0:c0 + 20000, None] + off_flat[None]).ravel()] = True
cid = np.flatnonzero(cand); del cand
cxyz = np.stack(np.unravel_index(cid, shape), 1) * h + lo + h / 2
tree = cKDTree(S)
d, near = tree.query(cxyz, k=1, distance_upper_bound=R + h, workers=-1)
del cxyz, tree
inside = d <= R - h / 2                               # binary core, always within the exact offset surface
Bf[cid[inside]] = True
log(f"VOXELS exact surface {len(ex)}; thin parts: {len(S)} surface samples, {len(cid)} voxels measured, "
    f"{int(inside.sum())} inside the {R:.2f} mm offset core")

# ---- 3. fill enclosed voids, keep one piece ----
B = ndimage.binary_fill_holes(B)
lab, n = ndimage.label(B)
del B
sizes = np.bincount(lab.ravel())[1:] * h ** 3
order = np.argsort(sizes)[::-1]
main = order[0] + 1
loose = [(round(float(sizes[k]), 3), [round(float(x), 1) for x in np.argwhere(lab == k + 1).mean(0) * h + lo])
         for k in order[1:]]
log(f"SHELLS_BEFORE {n}; main {sizes[order[0]]:.1f} mm3; loose pieces (mm3, centre mm): {loose[:12]}")
big_loose = [l for l in loose if l[0] >= MIN_SHELL_MM3]
solid = lab == main
del lab

# ---- 4. surface ----
# start from the kept voxels (filled interiors stay solid); the surfaces come from the ramps below
F = solid.astype(np.float32)
Ff = F.reshape(-1)
# kept parts: their surface voxels take the signed-distance ramp in place of the on/off voxel
Ff[ex] = 0.0
for sv_, band_, ramp_ in zip(ex_ids, ex_band, ex_ramp):
    if solid.reshape(-1)[sv_].any():                  # only parts that are in the kept piece
        Ff[band_] = np.maximum(Ff[band_], ramp_)
del ex_ids, ex_band, ex_ramp, ex
# thin parts: a sub-voxel ramp whose 0.5 level is exactly R from the original surface (only parts kept in step 3)
keep = np.isfinite(d) & solid.reshape(-1)[S_vox[np.minimum(near, len(S) - 1)]]
ramp = np.clip(0.5 + (R - d[keep]) / h, 0, 1).astype(np.float32)
Ff[cid[keep]] = np.maximum(Ff[cid[keep]], ramp)
del d, near, cid, keep, ramp, S, S_vox
# flat bottom: every column whose lowest solid lies within FLAT_MM of the bed is filled down to one bed plane at
# the model's lowest point (the original's underside is tilted, up to ~0.3 mm at print scale); the plane is a
# sub-voxel ramp too, so the whole underside comes out at exactly one height
Fb = F > 0.5
has = Fb.any(axis=2); kz = np.argmax(Fb, axis=2); del Fb
k0 = int(kz[has].min()); kf = int(round(FLAT_MM / h))
cols = has & (kz - k0 <= kf)
# leave the outermost ring of columns alone: the base's own rounded bottom edge stays as modelled (filling it would
# give the lip a voxel-stepped outline in plan)
cols = ndimage.binary_erosion(cols, iterations=1)
Z_BED = float(P[:, 2].min())
bed = np.clip(0.5 + (lo[2] + (np.arange(NZ) + 0.5) * h - Z_BED) / h, 0, 1).astype(np.float32)
zz = np.arange(NZ)[None, None, :]
fill = cols[:, :, None] & (zz >= k0 - 2) & (zz <= kz[:, :, None])
before = float((F > 0.5).sum())
F[fill] = np.maximum(F[fill], np.broadcast_to(bed[None, None, :], F.shape)[fill]); del fill, zz
# and cut at the bed plane: nothing may reach below the model's lowest point (a voxel-deep lip formed round the
# base outline without this)
kc = k0 + 2
cut = int(((F[:, :, :kc] > 0.5) & (bed[None, None, :kc] <= 0.5)).sum())
F[:, :, :kc] = np.minimum(F[:, :, :kc], bed[None, None, :kc])
log(f"FLAT bottom at z {Z_BED:.3f}: {int(cols.sum())} columns, {int(cols.sum()) * h * h:.0f} mm2 on the bed, "
    f"{(float((F > 0.5).sum()) - before) * h ** 3:.2f} mm3 net added; {cut} voxels below the bed plane cut")
# clean up the final field itself: the full offset can seal openings the core left open (e.g. open tube ends),
# so fill any sealed cavities, keep only the main piece, and keep values off the exact surface level
Fb = F > 0.5
filled = ndimage.binary_fill_holes(Fb)
cav = int((filled & ~Fb).sum()); F[filled & ~Fb] = 1.0
del Fb
lab2, n2 = ndimage.label(filled); del filled
if n2 > 1:
    sz = np.bincount(lab2.ravel()); sz[0] = 0
    F[(lab2 > 0) & (lab2 != np.argmax(sz))] = 0.0
del lab2
# where two offset surfaces just touch, the field sits at the surface level and marching cubes makes vertices
# that coincide once stored as float32 (STL): push such values to the solid side, giving a tiny solid bridge
F[np.abs(F - 0.5) < 0.01] = np.float32(0.51)
log(f"FIELD sealed cavities filled {cav * h ** 3:.1f} mm3; pieces {n2} -> 1")
nz = np.argwhere(F > 0.01); a0 = np.maximum(nz.min(0) - 3, 0); a1 = nz.max(0) + 4; del nz, solid
sub = F[a0[0]:a1[0], a0[1]:a1[1], a0[2]:a1[2]]
del F
verts, faces, _, _ = measure.marching_cubes(np.pad(sub, 1), level=0.5, spacing=(h, h, h))
del sub
verts += lo + (a0 - 1) * h + h / 2                   # grid point i is the centre of voxel i: lo + (i + 1/2) h
log(f"SURFACE {len(faces)} triangles before decimation")
# thickening adds a little at the very top, so fit the finished solid to the exact height (one uniform scale)
Z0 = float(verts[:, 2].min()); FIT = HEIGHT_MM / (float(verts[:, 2].max()) - Z0)
verts[:, 2] -= Z0; verts *= FIT
log(f"FIT solid was {HEIGHT_MM / FIT:.2f} mm tall -> {HEIGHT_MM:.2f} mm (uniform scale {FIT:.5f}); "
    f"final scale 1:{1000 / (K * FIT):.1f}; bottom moved {-Z0:+.3f} mm to z = 0")

# ---- 5. Blender objects: the print, plus the scaled original for comparison ----
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)
scene = bpy.context.scene
scene.unit_settings.system = 'METRIC'; scene.unit_settings.scale_length = 0.001; scene.unit_settings.length_unit = 'MILLIMETERS'

pm = bpy.data.meshes.new("Hoop_print")
pm.from_pydata(verts.tolist(), [], faces[:, ::-1].tolist())   # outward normals
pm.validate(); pm.update()
pr = bpy.data.objects.new("Hoop_print", pm); scene.collection.objects.link(pr)
if len(pm.polygons) > TARGET_TRIS:
    mod = pr.modifiers.new("Decimate", 'DECIMATE'); mod.ratio = TARGET_TRIS / len(pm.polygons)
    bpy.context.view_layer.objects.active = pr; pr.select_set(True)
    bpy.ops.object.modifier_apply(modifier=mod.name)
# marching cubes + decimation can leave zero-volume slivers where several surfaces meet (seen at the base's
# bottom edge): drop every mesh piece but the main body, provided each is negligible, and log them
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
nv = len(pm.vertices)
ev = np.empty(len(pm.edges) * 2, np.int64); pm.edges.foreach_get("vertices", ev); ev = ev.reshape(-1, 2)
ncomp, vlab = connected_components(coo_matrix((np.ones(len(ev)), (ev[:, 0], ev[:, 1])), shape=(nv, nv)), directed=False)
strays = []
if ncomp > 1:
    main_c = np.argmax(np.bincount(vlab))
    bm2 = bmesh.new(); bm2.from_mesh(pm); bm2.verts.ensure_lookup_table()
    drop_f = []
    for k in range(ncomp):
        if k == main_c:
            continue
        fs = list({f for v in np.nonzero(vlab == k)[0] for f in bm2.verts[v].link_faces})
        vol_k = abs(sum(f.verts[0].co.dot(f.verts[1].co.cross(f.verts[2].co)) for f in fs if len(f.verts) == 3)) / 6
        strays.append((len(fs), round(vol_k, 5), [round(c_, 2) for c_ in np.mean([f.calc_center_median()[:] for f in fs], 0)]))
        assert vol_k < 0.01 and len(fs) < 100, f"stray piece too big to drop silently: {strays[-1]}"
        drop_f += fs
    bmesh.ops.delete(bm2, geom=drop_f, context='FACES')
    bmesh.ops.delete(bm2, geom=[v for v in bm2.verts if not v.link_faces], context='VERTS')
    bm2.to_mesh(pm); bm2.free(); pm.update()
log(f"STRAYS dropped {len(strays)} slivers (faces, volume mm3, centre mm): {strays}")
mat = bpy.data.materials.new("Print"); mat.diffuse_color = (0.85, 0.85, 0.85, 1); pm.materials.append(mat)

# the same hoop from the original model (net included), in the print's frame, hidden: for side-by-side checks
rb = bmesh.new(); rb.from_mesh(ref_mesh); rb.transform(src_world)
bmesh.ops.delete(rb, geom=[f for f in rb.faces if (f.calc_center_median().y > 0) == (KEEP_SIDE < 0)], context='FACES')
bmesh.ops.delete(rb, geom=[v for v in rb.verts if not v.link_faces], context='VERTS')
for v in rb.verts:
    v.co = Vector((((np.array(v.co[:]) - ORIGIN) * K - (0.0, 0.0, Z0)) * FIT).tolist())   # same frame as the print
rm = bpy.data.meshes.new("Original_scaled"); rb.to_mesh(rm); rb.free()
for m in ref_mats:
    rm.materials.append(m)
ref = bpy.data.objects.new("Original_scaled", rm)
coll = bpy.data.collections.new("Reference (original, scaled)"); scene.collection.children.link(coll); coll.objects.link(ref)
ref.hide_set(True); ref.hide_render = True

# ---- 6. check ----
bm = bmesh.new(); bm.from_mesh(pm)
open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
nonman = sum(1 for e in bm.edges if len(e.link_faces) > 2)
vol = bm.calc_volume(signed=True)
bm.free()
dims = [round(v, 2) for v in pr.dimensions]
co = np.empty(len(pm.vertices) * 3, np.float32); pm.vertices.foreach_get("co", co)
n_f32 = len(np.unique(co.reshape(-1, 3), axis=0))      # what an STL reader sees after welding by position
log(f"CHECK_F32 vertices {len(pm.vertices)}, distinct as float32 {n_f32} (coincident {len(pm.vertices) - n_f32})")
log(f"CHECK tris {len(pm.polygons)} open_edges {open_e} non_manifold_edges {nonman} volume_cm3 {vol / 1000:.2f}")
log(f"SIZE_MM {dims} (height {dims[2]} mm = {dims[2] / 25.4:.3f} in)")
log(f"LOOSE_DROPPED {len(loose)} pieces, {len(big_loose)} of them >= {MIN_SHELL_MM3} mm3: {big_loose}")

bpy.ops.wm.save_as_mainfile(filepath=OUT_BLEND, compress=True)
for o in bpy.data.objects:
    o.select_set(o is pr)
bpy.context.view_layer.objects.active = pr
bpy.ops.wm.stl_export(filepath=OUT_STL, ascii_format=False, export_selected_objects=True, global_scale=1.0,
                      use_scene_unit=False)
log("SAVED", OUT_BLEND, OUT_STL)
