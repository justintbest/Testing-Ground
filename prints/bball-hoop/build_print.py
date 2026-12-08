# One basketball hoop from "BBall Hoop.blend" -> a single closed, printable solid, HEIGHT_MM tall.
# Run (cloud, arena-print-cloud's env.sh; needs scipy + scikit-image in the cloud venv):
#   blender -b "BBall Hoop.blend" --python build_print.py -- <out.blend> <out.stl> [height_mm]
#
# The Rhino meshes are not print-ready: most parts are open surfaces, some are non-manifold, and at 1:39 the rim,
# brackets and backboard glass are only 0.4-0.6 mm. So the print is rebuilt on a voxel grid:
#   - thick, closed parts are voxelised as they are (their size doesn't change);
#   - thin or open parts are thickened to at least MIN_WALL_MM (a uniform offset of MIN_WALL_MM / 2);
#   - enclosed voids are filled, loose crumbs are dropped, and the surface is extracted and decimated.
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
THIN_MM = 1.0              # parts thinner than this (smallest bbox side), or not closed, get thickened
MIN_WALL_MM = 0.72         # thickened parts end up at least this thick (>= 0.70 mm after the final height fit)
SAMPLE_MM = 0.07           # spacing of the surface samples the thickening distances are measured to
DROP_MATERIALS = ("Net",)  # material-name prefixes left out
MIN_SHELL_MM3 = 0.5        # loose pieces smaller than this are dropped and reported
SMOOTH_SIGMA = 0.6         # voxels; softens the voxel steps before the surface is extracted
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

def flat_ids(pts):
    v = np.floor((pts - lo) / h).astype(np.int64)
    return (v[:, 0] * NY + v[:, 1]) * NZ + v[:, 2]

B = np.zeros(shape, bool); Bf = B.reshape(-1)
ex = np.unique(flat_ids(surface_samples(exact_tris, h * 0.5)))
Bf[ex] = True                                         # exact parts: their surface; fill_holes fills them below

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
del ex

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
# exact parts and filled interiors: the kept voxels, lightly smoothed
F = ndimage.gaussian_filter(solid.astype(np.float32), SMOOTH_SIGMA)
# thin parts: a sub-voxel ramp whose 0.5 level is exactly R from the original surface (only parts kept in step 3)
keep = np.isfinite(d) & solid.reshape(-1)[S_vox[np.minimum(near, len(S) - 1)]]
ramp = np.clip(0.5 + (R - d[keep]) / h, 0, 1).astype(np.float32)
Ff = F.reshape(-1)
Ff[cid[keep]] = np.maximum(Ff[cid[keep]], ramp)
del d, near, cid, keep, ramp, S, S_vox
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
# flat bottom: fill every column whose lowest solid lies within FLAT_MM of the bed plane down to that plane,
# so the whole base underside sits on the bed (the original's underside is tilted, up to ~0.3 mm at print scale)
Fb = F > 0.5
has = Fb.any(axis=2); kz = np.argmax(Fb, axis=2); del Fb
k0 = int(kz[has].min()); kf = int(round(FLAT_MM / h))
cols = has & (kz > k0) & (kz - k0 <= kf)
zz = np.arange(NZ)[None, None, :]
fill = cols[:, :, None] & (zz >= k0) & (zz < kz[:, :, None])
n_fill = int(fill.sum()); F[fill] = 1.0; del fill, zz
log(f"FLAT bottom: {int(cols.sum())} columns filled down to the bed ({n_fill * h ** 3:.2f} mm3), "
    f"bed contact now {int((has & (kz - k0 <= kf)).sum()) * h * h:.0f} mm2")
nz = np.argwhere(F > 0.01); a0 = np.maximum(nz.min(0) - 3, 0); a1 = nz.max(0) + 4; del nz, solid
sub = F[a0[0]:a1[0], a0[1]:a1[1], a0[2]:a1[2]]
del F
verts, faces, _, _ = measure.marching_cubes(np.pad(sub, 1), level=0.5, spacing=(h, h, h))
del sub
verts += lo + (a0 - 1) * h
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
