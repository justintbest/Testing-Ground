# Checks cloth_wind_slider.blend: drives the modifier's Time slider like a user would and measures each result.
#   blender -b cloth_wind_slider.blend --python check_cloth_slider.py
import time, bpy
import numpy as np

ob = bpy.data.objects["Curtain"]; mod = ob.modifiers["Cloth | Wind Curtain"]; ng = mod.node_group
ident = {s.name: s.identifier for s in ng.interface.items_tree if getattr(s, "in_out", None) == 'INPUT'}
def get(name): return getattr(mod.properties.inputs, ident[name]).value
def set_(name, v): getattr(mod.properties.inputs, ident[name]).value = v
rows, cols, panels = get("Rows"), get("Columns"), get("Panels")
shipped = {k: get(k) for k in ("Time", "Smoothing", "Rod and Rings")}

def evaluate(t, smoothing=0, hardware=False):
    set_("Time", t); set_("Smoothing", smoothing); set_("Rod and Rings", hardware)
    ob.update_tag(refresh={'OBJECT', 'DATA'})                  # what the UI does on a slider drag
    t0 = time.perf_counter(); dg = bpy.context.evaluated_depsgraph_get(); dg.update(); el = time.perf_counter() - t0
    me = ob.evaluated_get(dg).to_mesh()
    V = np.array([v.co[:] for v in me.vertices]); E = np.array([e.vertices[:] for e in me.edges]); nv = len(me.vertices)
    ob.evaluated_get(dg).to_mesh_clear()
    return V, E, el, nv

warn = [(w.type, w.message) for w in mod.node_warnings] if hasattr(mod, "node_warnings") else []
print("NODE WARNINGS:", warn or "none")
R, E, _, _ = evaluate(0.0)
print(f"CLOTH: {panels} panels x {cols} x {rows} = {len(R)} points, {len(E)} edges (Smoothing 0, no rod, for the checks)")
L0 = np.linalg.norm(R[E[:, 0]] - R[E[:, 1]], axis=1)
iy = np.arange(len(R)) % rows
pin, bottom = iy == rows - 1, iy == 0
wall, floor = -get("Wall Offset"), -get("Floor Drop")
print(f"{'Time s':>7} {'eval s':>7} {'pins moved':>10} {'stretch mean/max %':>19} {'blown in: mean/max y m':>23} {'hem lift m':>10} "
      f"{'min y (wall {:.2f})'.format(wall):>17} {'min z (floor {:.2f})'.format(floor):>19} nan")
for t in (0.0, 0.5, 1.0, 2.0, 3.0, 4.0, 6.0, 8.0):
    V, _, el, _ = evaluate(t)
    L = np.linalg.norm(V[E[:, 0]] - V[E[:, 1]], axis=1); s = L / L0 - 1
    lift = V[bottom, 2].mean() - R[bottom, 2].mean()
    print(f"{t:7.1f} {el:7.3f} {np.abs(V[pin] - R[pin]).max():10.2e} {s.mean() * 100:9.2f} / {s.max() * 100:6.2f} "
          f"{V[~pin, 1].mean():11.3f} / {V[:, 1].max():6.3f} {lift:10.3f} {V[:, 1].min():17.4f} {V[:, 2].min():19.4f} {bool(np.isnan(V).any())}")
# determinism: the same Time gives the same cloth, whatever came before and whatever the scene frame is
A = evaluate(3.0)[0]; evaluate(5.0); B = evaluate(3.0)[0]
bpy.context.scene.frame_set(137); C = evaluate(3.0)[0]; bpy.context.scene.frame_set(1)
print("REPEATABLE: Time 3 after Time 5 identical:", np.array_equal(A, B), "| at scene frame 137 identical:", np.array_equal(A, C))
# responsiveness with the shipped settings (Smoothing and rod as shipped)
for t in (1.0, 3.0, 4.0, 6.0, 10.0):
    _, _, el, nv = evaluate(t, shipped["Smoothing"], shipped["Rod and Rings"])
    print(f"SCRUB COST at Time {t:4.1f} s: {el:.3f} s per update ({int(t * get('Steps per Second'))} steps, {nv} vertices out)")
for k, v in shipped.items(): set_(k, v)
