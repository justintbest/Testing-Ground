# Builds cloth_wind_slider.blend: a geometry-nodes cloth tool for sheer curtain panels blowing in from a veranda.
# Its "Time" input is a slider on the modifier: the cloth is re-simulated from rest to that time inside a Repeat Zone
# on every change, so it never reads the scene frame. Drag Time back and forth and the curtains blow and settle,
# the same way every time.
#   blender -b --python build_cloth_slider.py -- <out.blend>
import sys, math, bpy

OUT = sys.argv[sys.argv.index("--") + 1]
bpy.ops.wm.read_factory_settings(use_empty=True)

# ------------------------------------------------------------------ helpers
class Tree:
    def __init__(self, name):
        self.ng = bpy.data.node_groups.new(name, "GeometryNodeTree")
        self.N, self.L = self.ng.nodes, self.ng.links
        self.frame = None
    def node(self, idname, x, y, label=None, **props):
        n = self.N.new(idname); n.location = (x, y)
        for k, v in props.items(): setattr(n, k, v)
        if label: n.label = label
        if self.frame is not None:
            n.parent = self.frame
            if hasattr(n, "location_absolute"): n.location_absolute = (x, y)
        return n
    def framed(self, label, color=None):
        f = self.N.new("NodeFrame"); f.label = label; f.label_size = 20; f.shrink = True
        if color: f.use_custom_color = True; f.color = color
        self.frame = f; return f
    def unframe(self): self.frame = None
    def link(self, a, b): self.L.new(a, b)
    def put(self, sock, v):
        if isinstance(v, bpy.types.NodeSocket): self.link(v, sock)
        elif v is not None: sock.default_value = v
    def inp(self, n, ident): return next(s for s in n.inputs if s.identifier == ident)
    # math on single values or fields
    def math(self, op, a, b=None, x=0, y=0, c=None, clamp=False):
        n = self.node("ShaderNodeMath", x, y, operation=op, use_clamp=clamp)
        self.put(n.inputs[0], a); self.put(n.inputs[1], b)
        if c is not None: self.put(n.inputs[2], c)
        return n.outputs[0]
    def imath(self, op, a, b, x=0, y=0):
        n = self.node("FunctionNodeIntegerMath", x, y, operation=op)
        self.put(n.inputs[0], a); self.put(n.inputs[1], b); return n.outputs[0]
    def vmath(self, op, a, b=None, x=0, y=0, scale=None):
        n = self.node("ShaderNodeVectorMath", x, y, operation=op)
        self.put(n.inputs[0], a)
        if b is not None: self.put(n.inputs[1], b)
        if scale is not None: self.put(n.inputs["Scale"], scale)
        return n.outputs["Value"] if op in ("LENGTH", "DOT_PRODUCT", "DISTANCE") else n.outputs["Vector"]
    def cmp_int(self, op, a, b, x=0, y=0):
        n = self.node("FunctionNodeCompare", x, y, data_type='INT', operation=op)
        self.put(self.inp(n, "A"), a); self.put(self.inp(n, "B"), b); return n.outputs[0]
    def bmath(self, op, a, b=None, x=0, y=0):
        n = self.node("FunctionNodeBooleanMath", x, y, operation=op)
        self.put(n.inputs[0], a)
        if b is not None: self.put(n.inputs[1], b)
        return n.outputs[0]
    def switch(self, kind, cond, f, t, x=0, y=0):
        n = self.node("GeometryNodeSwitch", x, y, input_type=kind)
        self.put(n.inputs["Switch"], cond); self.put(n.inputs["False"], f); self.put(n.inputs["True"], t)
        return n.outputs[0]
    def named(self, name, kind, x=0, y=0):
        n = self.node("GeometryNodeInputNamedAttribute", x, y, data_type=kind); self.put(n.inputs["Name"], name)
        return n.outputs["Attribute"]
    def store(self, geo, name, value, kind, x=0, y=0, domain='POINT'):
        n = self.node("GeometryNodeStoreNamedAttribute", x, y, data_type=kind, domain=domain)
        self.put(n.inputs["Geometry"], geo); self.put(n.inputs["Name"], name); self.put(n.inputs["Value"], value)
        return n.outputs[0]
    def at_index(self, value, index, kind, x=0, y=0):
        n = self.node("GeometryNodeFieldAtIndex", x, y, domain='POINT', data_type=kind)
        self.put(n.inputs["Value"], value); self.put(n.inputs["Index"], index); return n.outputs[0]
    def combine(self, xv, yv, zv, x=0, y=0):
        n = self.node("ShaderNodeCombineXYZ", x, y)
        for i, v in enumerate((xv, yv, zv)): self.put(n.inputs[i], v)
        return n.outputs[0]
    def separate(self, v, x=0, y=0):
        n = self.node("ShaderNodeSeparateXYZ", x, y); self.put(n.inputs[0], v); return n.outputs
    def group(self, tree, x, y, **inputs):
        n = self.node("GeometryNodeGroup", x, y); n.node_tree = tree.ng
        for k, v in inputs.items(): self.put(n.inputs[k], v)
        return n

def sock(ng, name, kind, default=None, lo=None, hi=None, subtype=None, panel=None, desc="", out=False):
    s = ng.interface.new_socket(name, in_out='OUTPUT' if out else 'INPUT', socket_type=kind, parent=panel)
    if subtype: s.subtype = subtype
    if default is not None: s.default_value = default
    if lo is not None: s.min_value = lo
    if hi is not None: s.max_value = hi
    s.description = desc
    return s


# ================================================================== the cloth solver
# Points are laid out panel by panel, column by column: index = panel*Columns*Rows + column*Rows + row (row 0 = hem).

# ------------------------------------------------------------------ Cloth | Spring Setup  (runs once)
# The springs are split into 12 sets in which no two springs share a point (left/right pairs by even and odd column,
# up/down by even and odd row, the same for the diagonals and for the bending springs two apart). Each set is then
# solved exactly in one go, set after set, which converges far faster than averaging every spring at once.
# For one set this works out each point's partner, the rest length to it and the weight this point uses
# (0 off the panel or when this point is pinned; a pinned partner can't move, so this point takes the whole fix),
# and stores them, so the solver doesn't redo it on every pass.
SETS = [((1, 0), False, 1, "Stiffness"), ((0, 1), True, 1, "Stiffness"), ((1, 1), False, 1, "Shear"), ((1, -1), False, 1, "Shear"),
        ((2, 0), False, 2, "Bending"), ((0, 2), True, 2, "Bending")]
SETS = [(o, ax, st, par, w) for (o, ax, st, w) in SETS for par in (0, 1)]
ss = Tree("Cloth | Spring Setup")
sock(ss.ng, "Geometry", 'NodeSocketGeometry')
for nm in ("Offset X", "Offset Y", "Columns", "Rows"): sock(ss.ng, nm, 'NodeSocketInt')
sock(ss.ng, "Parity on Rows", 'NodeSocketBool', False); sock(ss.ng, "Parity Step", 'NodeSocketInt', 1); sock(ss.ng, "Parity", 'NodeSocketInt', 0)
sock(ss.ng, "Weight", 'NodeSocketFloat', 1.0)
for nm in ("Index Name", "Length Name", "Weight Name"): sock(ss.ng, nm, 'NodeSocketString')
sock(ss.ng, "Geometry", 'NodeSocketGeometry', out=True)
gi = ss.node("NodeGroupInput", -1900, 0); go = ss.node("NodeGroupOutput", 1300, 0)
idx = ss.node("GeometryNodeInputIndex", -1900, 300).outputs[0]
psize = ss.imath('MULTIPLY', gi.outputs["Columns"], gi.outputs["Rows"], -1700, 450)
local = ss.imath('FLOORED_MODULO', idx, psize, -1550, 450)
base = ss.imath('SUBTRACT', idx, local, -1400, 450)
ix = ss.imath('DIVIDE_FLOOR', local, gi.outputs["Rows"], -1500, 300)
iy = ss.imath('FLOORED_MODULO', idx, gi.outputs["Rows"], -1500, 150)
key = ss.imath('FLOORED_MODULO', ss.imath('DIVIDE_FLOOR', ss.switch('INT', gi.outputs["Parity on Rows"], ix, iy, -1300, 500), gi.outputs["Parity Step"], -1150, 500), 2, -1000, 500)
fwd = ss.cmp_int('EQUAL', key, gi.outputs["Parity"], -850, 500)                 # this point's spring in the set goes forward or back
ox = ss.switch('INT', fwd, ss.imath('MULTIPLY', gi.outputs["Offset X"], -1, -850, 350), gi.outputs["Offset X"], -700, 350)
oy = ss.switch('INT', fwd, ss.imath('MULTIPLY', gi.outputs["Offset Y"], -1, -850, 200), gi.outputs["Offset Y"], -700, 200)
jx = ss.imath('ADD', ix, ox, -550, 300); jy = ss.imath('ADD', iy, oy, -550, 150)
v1 = ss.bmath('AND', ss.cmp_int('GREATER_EQUAL', jx, 0, -400, 400), ss.cmp_int('LESS_THAN', jx, gi.outputs["Columns"], -400, 250), -250, 350)
v2 = ss.bmath('AND', ss.cmp_int('GREATER_EQUAL', jy, 0, -400, 100), ss.cmp_int('LESS_THAN', jy, gi.outputs["Rows"], -400, -50), -250, 50)
valid = ss.bmath('AND', v1, v2, -100, 200)
nidx = ss.switch('INT', valid, idx, ss.imath('ADD', base, ss.imath('ADD', ss.imath('MULTIPLY', jx, gi.outputs["Rows"], -400, -200), jy, -250, -200), -150, -250), -50, -150)
rest = ss.named("cloth_rest", 'FLOAT_VECTOR', -100, -350); pin = ss.named("cloth_pin", 'BOOLEAN', -100, -500)
L0 = ss.vmath('DISTANCE', ss.at_index(rest, nidx, 'FLOAT_VECTOR', 100, -350), rest, 300, -350)
share = ss.switch('FLOAT', ss.at_index(pin, nidx, 'BOOLEAN', 100, -550), 0.5, 1.0, 300, -550)
w = ss.switch('FLOAT', valid, 0.0, gi.outputs["Weight"], 100, 200)
m = ss.switch('FLOAT', pin, ss.math('MULTIPLY', w, share, 450, -450), 0.0, 600, -300)
g = ss.store(gi.outputs["Geometry"], gi.outputs["Index Name"], nidx, 'INT', 600, 100)
g = ss.store(g, gi.outputs["Length Name"], L0, 'FLOAT', 850, 100)
g = ss.store(g, gi.outputs["Weight Name"], m, 'FLOAT', 1100, 100)
ss.link(g, go.inputs["Geometry"])

# ------------------------------------------------------------------ Cloth | Spring  (every pass)
# One distance constraint: how far this point moves toward or away from its partner in the set.
sp = Tree("Cloth | Spring")
for nm in ("Index Name", "Length Name", "Weight Name"): sock(sp.ng, nm, 'NodeSocketString')
sock(sp.ng, "Correction", 'NodeSocketVector', out=True)
gi = sp.node("NodeGroupInput", -900, 0); go = sp.node("NodeGroupOutput", 700, 0)
pos = sp.node("GeometryNodeInputPosition", -600, 250).outputs[0]
d = sp.vmath('SUBTRACT', sp.at_index(pos, sp.named(gi.outputs["Index Name"], 'INT', -600, 100), 'FLOAT_VECTOR', -400, 200), pos, -200, 200)
ln = sp.vmath('LENGTH', d, None, 0, 100)
k = sp.math('MULTIPLY', sp.math('DIVIDE', sp.math('SUBTRACT', ln, sp.named(gi.outputs["Length Name"], 'FLOAT', -200, -100), 200, 0),
                                sp.math('MAXIMUM', ln, 1e-6, 200, -150), 350, 0), sp.named(gi.outputs["Weight Name"], 'FLOAT', 200, -300), 500, -100)
sp.link(sp.vmath('SCALE', d, None, 550, 150, scale=k), go.inputs["Correction"])

# ------------------------------------------------------------------ Cloth | Solve Constraints  (one pass)
# The 12 spring sets one after another, then the tethers: no point may end up farther from its column's pin on the
# rod than it hangs at rest, which stops long panels sagging under their own weight.
sv = Tree("Cloth | Solve Constraints")
sock(sv.ng, "Geometry", 'NodeSocketGeometry'); sock(sv.ng, "Geometry", 'NodeSocketGeometry', out=True)
gi = sv.node("NodeGroupInput", -600, 0); go = sv.node("NodeGroupOutput", 3600, 0)
g = gi.outputs["Geometry"]
for i, ((dx, dy), ax, st, par, wname) in enumerate(SETS):
    gnode = sv.group(sp, -300 + i * 240, -300, **{"Index Name": f"cloth_n{i}", "Length Name": f"cloth_L{i}", "Weight Name": f"cloth_m{i}"})
    gnode.label = f"{wname} {dx:+d},{dy:+d} set {par}"
    spn = sv.node("GeometryNodeSetPosition", -100 + i * 240, 0, label=gnode.label)
    sv.link(g, spn.inputs["Geometry"]); sv.link(gnode.outputs["Correction"], spn.inputs["Offset"]); g = spn.outputs[0]
anc = sv.named("cloth_anchor", 'FLOAT_VECTOR', 2700, -300); tl = sv.named("cloth_tether", 'FLOAT', 2700, -450)
dv = sv.vmath('SUBTRACT', sv.node("GeometryNodeInputPosition", 2700, -150).outputs[0], anc, 2900, -200)
sc_ = sv.math('MINIMUM', sv.math('DIVIDE', tl, sv.math('MAXIMUM', sv.vmath('LENGTH', dv, None, 2900, -400), 1e-6, 3050, -400), 3150, -350), 1.0, 3250, -300)
teth = sv.node("GeometryNodeSetPosition", 3400, 0, label="Tethers to the rod")
sv.link(g, teth.inputs["Geometry"]); sv.link(sv.vmath('ADD', anc, sv.vmath('SCALE', dv, None, 3250, -150, scale=sc_), 3350, -200), teth.inputs["Position"])
sv.link(teth.outputs[0], go.inputs["Geometry"])

# ------------------------------------------------------------------ Cloth | Wind
# Wind velocity at each point at a given time: a steady breeze that gusts (1D noise over time), turbulence that
# varies across the cloth (4D noise over position and time), a finer, faster flutter on top, all eased in over the
# ramp. Time comes in as a value: nothing here reads the scene time.
wd = Tree("Cloth | Wind")
for nm, kind, dv_ in (("Time", 'NodeSocketFloat', 0.0), ("Direction", 'NodeSocketVector', (0.0, 1.0, 0.15)), ("Speed", 'NodeSocketFloat', 3.5),
                      ("Gustiness", 'NodeSocketFloat', 0.7), ("Gust Rate", 'NodeSocketFloat', 0.45), ("Turbulence", 'NodeSocketFloat', 0.35),
                      ("Turbulence Scale", 'NodeSocketFloat', 1.2), ("Flutter", 'NodeSocketFloat', 0.25), ("Seed", 'NodeSocketFloat', 0.0), ("Ramp", 'NodeSocketFloat', 0.6)):
    sock(wd.ng, nm, kind, dv_)
sock(wd.ng, "Wind", 'NodeSocketVector', out=True)
gi = wd.node("NodeGroupInput", -1000, 0); go = wd.node("NodeGroupOutput", 1300, 0)
dirn = wd.vmath('NORMALIZE', gi.outputs["Direction"], None, -600, 300)
w_g = wd.math('ADD', wd.math('MULTIPLY', gi.outputs["Time"], gi.outputs["Gust Rate"], -800, 150), wd.math('MULTIPLY', gi.outputs["Seed"], 7.31, -800, 0), -600, 100)
n1 = wd.node("ShaderNodeTexNoise", -400, 150, label="Gusts over time", noise_dimensions='1D')
wd.put(n1.inputs["W"], w_g); n1.inputs["Scale"].default_value = 1.0; n1.inputs["Detail"].default_value = 2.0
gust = wd.math('MAXIMUM', wd.math('ADD', 1.0, wd.math('MULTIPLY', gi.outputs["Gustiness"], wd.math('MULTIPLY', wd.math('SUBTRACT', n1.outputs["Factor"], 0.5, -200, 150), 4.0, 0, 150), 200, 150), 400, 150), 0.0, 550, 150)
spd = wd.math('MULTIPLY', gi.outputs["Speed"], gust, 650, 150)
base = wd.vmath('SCALE', dirn, None, 800, 300, scale=spd)
w_t = wd.math('ADD', wd.math('MULTIPLY', gi.outputs["Time"], wd.math('MULTIPLY', gi.outputs["Gust Rate"], 2.5, -800, -300), -600, -250), wd.math('MULTIPLY', gi.outputs["Seed"], 3.7, -600, -400), -400, -300)
P_ = wd.node("GeometryNodeInputPosition", -400, -450).outputs[0]
n4 = wd.node("ShaderNodeTexNoise", -200, -250, label="Turbulence", noise_dimensions='4D')
wd.link(P_, n4.inputs["Vector"]); wd.put(n4.inputs["W"], w_t); wd.put(n4.inputs["Scale"], gi.outputs["Turbulence Scale"]); n4.inputs["Detail"].default_value = 1.0
turb = wd.vmath('SCALE', wd.vmath('SUBTRACT', n4.outputs["Color"], (0.5, 0.5, 0.5), 0, -250), None, 200, -250, scale=wd.math('MULTIPLY', gi.outputs["Turbulence"], wd.math('MULTIPLY', gi.outputs["Speed"], 2.0, 0, -450), 200, -400))
n5 = wd.node("ShaderNodeTexNoise", -200, -650, label="Flutter (fine, fast)", noise_dimensions='4D')
wd.link(P_, n5.inputs["Vector"]); wd.put(n5.inputs["W"], wd.math('MULTIPLY', w_t, 4.0, -400, -650))
wd.put(n5.inputs["Scale"], wd.math('MULTIPLY', gi.outputs["Turbulence Scale"], 4.0, -400, -800)); n5.inputs["Detail"].default_value = 0.0
flut = wd.vmath('SCALE', wd.vmath('SUBTRACT', n5.outputs["Color"], (0.5, 0.5, 0.5), 0, -650), None, 200, -650, scale=wd.math('MULTIPLY', gi.outputs["Flutter"], wd.math('MULTIPLY', spd, 2.0, 0, -850), 200, -800))
ramp = wd.node("ShaderNodeMapRange", 500, -450, label="Ease in", interpolation_type='SMOOTHSTEP', clamp=True)
wd.put(ramp.inputs["Value"], gi.outputs["Time"]); ramp.inputs["From Min"].default_value = 0.0; wd.put(ramp.inputs["From Max"], gi.outputs["Ramp"])
wd.link(wd.vmath('SCALE', wd.vmath('ADD', wd.vmath('ADD', base, turb, 800, 0), flut, 950, -100), None, 1100, -150, scale=ramp.outputs["Result"]), go.inputs["Wind"])

# ================================================================== Cloth | Wind Curtain (the modifier)
cw = Tree("Cloth | Wind Curtain")
ng = cw.ng; ng.description = "Sheer curtain panels blown by wind. Drag Time: the cloth is simulated from rest to that time, independent of the scene frame."
ng.is_modifier = True
sock(ng, "Geometry", 'NodeSocketGeometry', out=True)
sock(ng, "Time", 'NodeSocketFloat', 4.5, 0.0, 120.0, 'TIME_ABSOLUTE', desc="Seconds since the wind started. Drag to scrub: the cloth is re-simulated from rest to this time")
pc = ng.interface.new_panel("Curtain")
sock(ng, "Panels", 'NodeSocketInt', 2, 1, 20, None, pc, "Number of curtain panels along the rod")
sock(ng, "Panel Width", 'NodeSocketFloat', 1.2, 0.05, 20.0, 'DISTANCE', pc, "Width each panel takes up on the rod, gathered")
sock(ng, "Gap", 'NodeSocketFloat', 0.08, 0.0, 10.0, 'DISTANCE', pc, "Space between panels on the rod")
sock(ng, "Height", 'NodeSocketFloat', 2.72, 0.05, 20.0, 'DISTANCE', pc, "Drop from the rod, hanging down from the object origin")
sock(ng, "Columns", 'NodeSocketInt', 48, 3, 400, None, pc, "Points across each panel. More is finer but slower")
sock(ng, "Rows", 'NodeSocketInt', 76, 3, 600, None, pc, "Points down each panel. More is finer but slower")
sock(ng, "Pleats", 'NodeSocketInt', 7, 1, 100, None, pc, "Gathers per panel: one between each pair of rings")
sock(ng, "Pleat Depth", 'NodeSocketFloat', 0.04, 0.0, 1.0, 'DISTANCE', pc, "Depth of the gathers at the rod (the fullness of the fabric). They ease out toward the hem")
sock(ng, "Hem Weight", 'NodeSocketFloat', 2.5, 1.0, 20.0, None, pc, "How much heavier the hem is than the body of the fabric")
pw = ng.interface.new_panel("Wind")
sock(ng, "Wind Direction", 'NodeSocketVector', (1.3, 0.7, 0.15), None, None, None, pw, "Direction the wind blows, in object space (+Y is into the room, +X along the rod)")
sock(ng, "Wind Speed", 'NodeSocketFloat', 3.5, 0.0, 50.0, None, pw, "Breeze speed, m/s")
sock(ng, "Gustiness", 'NodeSocketFloat', 0.75, 0.0, 3.0, None, pw, "How much the breeze rises and falls")
sock(ng, "Gust Rate", 'NodeSocketFloat', 0.4, 0.0, 10.0, None, pw, "How quickly the gusts come and go")
sock(ng, "Turbulence", 'NodeSocketFloat', 0.5, 0.0, 3.0, None, pw, "Swirl that varies across the cloth")
sock(ng, "Turbulence Scale", 'NodeSocketFloat', 1.0, 0.01, 50.0, None, pw, "Size of the swirls (higher is smaller)")
sock(ng, "Flutter", 'NodeSocketFloat', 0.12, 0.0, 3.0, None, pw, "Fine, quick ripples on top of the swirl")
sock(ng, "Wind Ramp", 'NodeSocketFloat', 0.8, 0.0, 10.0, 'TIME_ABSOLUTE', pw, "Time for the wind to ease in from still air")
sock(ng, "Seed", 'NodeSocketInt', 0, 0, 100000, None, pw, "A different gust pattern")
pf = ng.interface.new_panel("Fabric")
sock(ng, "Lightness", 'NodeSocketFloat', 3.0, 0.0, 50.0, None, pf, "How strongly air pushes the fabric (voile = high, heavy drape = low)")
sock(ng, "Gravity", 'NodeSocketFloat', 9.81, 0.0, 100.0, None, pf, "m/s²")
sock(ng, "Damping", 'NodeSocketFloat', 0.8, 0.0, 20.0, None, pf, "Air drag on the cloth's own motion, per second")
sock(ng, "Stiffness", 'NodeSocketFloat', 1.0, 0.0, 1.0, 'FACTOR', pf, "Resistance to stretching")
sock(ng, "Shear", 'NodeSocketFloat', 0.6, 0.0, 1.0, 'FACTOR', pf, "Resistance to skewing")
sock(ng, "Bending", 'NodeSocketFloat', 0.5, 0.0, 1.0, 'FACTOR', pf, "Resistance to folding. Low gives fine soft folds; higher keeps the pleats crisp")
pk = ng.interface.new_panel("Collision")
sock(ng, "Wall Collision", 'NodeSocketBool', True, None, None, None, pk, "Stop the cloth at a flat wall behind the rod")
sock(ng, "Wall Offset", 'NodeSocketFloat', 0.12, 0.0, 10.0, 'DISTANCE', pk, "Distance from the rod line back to that wall (object -Y)")
sock(ng, "Floor Collision", 'NodeSocketBool', True, None, None, None, pk, "Stop the cloth at the floor")
sock(ng, "Floor Drop", 'NodeSocketFloat', 2.8, 0.0, 50.0, 'DISTANCE', pk, "Distance from the object origin down to the floor")
ph = ng.interface.new_panel("Rod and Rings")
sock(ng, "Rod and Rings", 'NodeSocketBool', True, None, None, None, ph, "Add the curtain rod, finials and a ring at each gather")
sock(ng, "Rod Radius", 'NodeSocketFloat', 0.014, 0.001, 1.0, 'DISTANCE', ph, "")
sock(ng, "Ring Radius", 'NodeSocketFloat', 0.024, 0.002, 1.0, 'DISTANCE', ph, "")
pq = ng.interface.new_panel("Quality"); pq.default_closed = True
sock(ng, "Steps per Second", 'NodeSocketInt', 30, 10, 600, None, pq, "Simulation steps per second of Time. Lower is faster to scrub, higher is steadier")
sock(ng, "Solver Iterations", 'NodeSocketInt', 3, 1, 50, None, pq, "Constraint passes per step. Higher is less stretchy, slower")
sock(ng, "Smoothing", 'NodeSocketInt', 2, 0, 4, None, pq, "Subdivision of the result (after the simulation, so it doesn't slow the cloth)")
pm = ng.interface.new_panel("Materials")
sock(ng, "Fabric Material", 'NodeSocketMaterial', None, None, None, None, pm, "")
sock(ng, "Hardware Material", 'NodeSocketMaterial', None, None, None, None, pm, "Rod, finials and rings")

X = -3000
gi = cw.node("NodeGroupInput", X - 300, 0)
gi_t = cw.node("NodeGroupInput", 300, 1300, label="Inputs")        # second input nodes, for tidy links
gi_h = cw.node("NodeGroupInput", 6000, -1300, label="Inputs")
W_, H_ = gi.outputs["Panel Width"], gi.outputs["Height"]

# 1 rest shape
cw.framed("1 | One panel at rest: hung from the origin and gathered into pleats, then repeated along the rod", (0.25, 0.3, 0.35))
grid = cw.node("GeometryNodeMeshGrid", X, 200)
for a, b in (("Size X", "Panel Width"), ("Size Y", "Height"), ("Vertices X", "Columns"), ("Vertices Y", "Rows")): cw.link(gi.outputs[b], grid.inputs[a])
geo = cw.store(grid.outputs["Mesh"], "UVMap", grid.outputs["UV Map"], 'FLOAT2', X + 200, 200, domain='CORNER')
tr = cw.node("GeometryNodeTransform", X + 400, 200)
cw.link(geo, tr.inputs["Geometry"]); tr.inputs["Rotation"].default_value = (math.radians(90), 0, 0)
cw.link(cw.combine(0, 0, cw.math('MULTIPLY', H_, -0.5, X + 200, 0), X + 350, 0), tr.inputs["Translation"])
sx = cw.separate(cw.node("GeometryNodeInputPosition", X + 400, -200).outputs[0], X + 550, -200)
zr = cw.math('DIVIDE', sx[2], H_, X + 700, -450)                                                  # 0 at the rod, -1 at the hem
phase = cw.math('MULTIPLY', cw.math('ADD', cw.math('DIVIDE', sx[0], W_, X + 700, -100), 0.5, X + 850, -100),
                cw.math('MULTIPLY', gi.outputs["Pleats"], 2 * math.pi, X + 700, -250), X + 1000, -100)
taper = cw.math('ADD', 1.0, cw.math('MULTIPLY', zr, 0.4, X + 850, -450), X + 1000, -450)          # pleats ease out to 60 %
flare = cw.math('SUBTRACT', 1.0, cw.math('MULTIPLY', zr, 0.06, X + 850, -600), X + 1000, -600)    # and the hem spreads 6 %
py = cw.math('MULTIPLY', cw.math('MULTIPLY', cw.math('SINE', phase, None, X + 1150, -100), gi.outputs["Pleat Depth"], X + 1300, -100), taper, X + 1450, -150)
sp1 = cw.node("GeometryNodeSetPosition", X + 1650, 200)
cw.link(tr.outputs[0], sp1.inputs["Geometry"]); cw.link(cw.combine(cw.math('MULTIPLY', sx[0], flare, X + 1300, -550), py, sx[2], X + 1550, -300), sp1.inputs["Position"])
spacing = cw.math('ADD', W_, gi.outputs["Gap"], X + 1650, -700)
line = cw.node("GeometryNodeMeshLine", X + 1850, -400, label="One point per panel")
cw.link(gi.outputs["Panels"], line.inputs["Count"]); cw.link(cw.combine(spacing, 0, 0, X + 1850, -700), line.inputs["Offset"])
half = cw.math('MULTIPLY', cw.math('SUBTRACT', gi.outputs["Panels"], 1, X + 1650, -850), -0.5, X + 1800, -850)
cw.link(cw.combine(cw.math('MULTIPLY', half, spacing, X + 1950, -850), 0, 0, X + 2100, -850), line.inputs["Start Location"])
iop = cw.node("GeometryNodeInstanceOnPoints", X + 2100, 200); cw.link(line.outputs[0], iop.inputs["Points"]); cw.link(sp1.outputs[0], iop.inputs["Instance"])
real = cw.node("GeometryNodeRealizeInstances", X + 2300, 200); cw.link(iop.outputs[0], real.inputs["Geometry"])
geo = cw.store(real.outputs[0], "cloth_rest", cw.node("GeometryNodeInputPosition", X + 2400, 0).outputs[0], 'FLOAT_VECTOR', X + 2500, 200)
geo = cw.store(geo, "cloth_prev", cw.node("GeometryNodeInputPosition", X + 2600, 0).outputs[0], 'FLOAT_VECTOR', X + 2700, 200)
iy = cw.imath('FLOORED_MODULO', cw.node("GeometryNodeInputIndex", X + 2600, -200).outputs[0], gi.outputs["Rows"], X + 2750, -200)
top = cw.cmp_int('EQUAL', iy, cw.imath('SUBTRACT', gi.outputs["Rows"], 1, X + 2750, -350), X + 2900, -250)
geo = cw.store(geo, "cloth_pin", top, 'BOOLEAN', X + 2900, 200)
hemrows = cw.math('MAXIMUM', cw.math('FLOOR', cw.math('MULTIPLY', gi.outputs["Rows"], 0.03, X + 2900, -500), None, X + 3050, -500), 1.0, X + 3200, -500)
hem = cw.math('LESS_THAN', iy, hemrows, X + 3200, -350)
geo = cw.store(geo, "cloth_mass", cw.switch('FLOAT', cw.math('GREATER_THAN', hem, 0.5, X + 3350, -350), 1.0, gi.outputs["Hem Weight"], X + 3350, -200), 'FLOAT', X + 3150, 200)
cw.unframe()

# 2 springs and tethers, worked out once
cw.framed("2 | Springs and tethers, worked out once before the simulation", (0.3, 0.3, 0.22))
for i, ((dx, dy), ax, st, par, wname) in enumerate(SETS):
    gnode = cw.group(ss, X + 200 + i * 230, -1100 - (i % 2) * 300, Geometry=geo, Columns=gi.outputs["Columns"], Rows=gi.outputs["Rows"], Weight=gi.outputs[wname],
                     **{"Offset X": dx, "Offset Y": dy, "Parity on Rows": ax, "Parity Step": st, "Parity": par,
                        "Index Name": f"cloth_n{i}", "Length Name": f"cloth_L{i}", "Weight Name": f"cloth_m{i}"})
    gnode.label = f"{wname} {dx:+d},{dy:+d} set {par}"
    geo = gnode.outputs["Geometry"]
idx_ = cw.node("GeometryNodeInputIndex", X + 2900, -1900).outputs[0]
aidx = cw.imath('ADD', cw.imath('SUBTRACT', idx_, cw.imath('FLOORED_MODULO', idx_, gi.outputs["Rows"], X + 3050, -2050), X + 3200, -1900),
                cw.imath('SUBTRACT', gi.outputs["Rows"], 1, X + 3200, -2050), X + 3350, -1900)                      # same column, top row
rest_ = cw.named("cloth_rest", 'FLOAT_VECTOR', X + 3350, -1650)
anchor = cw.at_index(rest_, aidx, 'FLOAT_VECTOR', X + 3550, -1700)
geo = cw.store(geo, "cloth_anchor", anchor, 'FLOAT_VECTOR', X + 3700, -1100)
geo = cw.store(geo, "cloth_tether", cw.vmath('DISTANCE', rest_, anchor, X + 3750, -1650), 'FLOAT', X + 3950, -1100)
cw.unframe()

# 3 steps
cw.framed("3 | How far to simulate: Time × Steps per Second", (0.35, 0.3, 0.2))
steps = cw.math('FLOOR', cw.math('MULTIPLY', gi_t.outputs["Time"], gi_t.outputs["Steps per Second"], 550, 1500), None, 750, 1500)
dt = cw.math('DIVIDE', 1.0, gi_t.outputs["Steps per Second"], 550, 1350)
cw.unframe()

# 4 the simulation
cw.framed("4 | Simulate: one Repeat Zone iteration per step (re-run from rest whenever Time changes)", (0.2, 0.33, 0.25))
ri = cw.node("GeometryNodeRepeatInput", 900, 300); ro = cw.node("GeometryNodeRepeatOutput", 5600, 300); ri.pair_with_output(ro)
cw.link(steps, ri.inputs["Iterations"]); cw.link(geo, ri.inputs["Geometry"])
t_now = cw.math('MULTIPLY', ri.outputs["Iteration"], dt, 1150, 900)
wind = cw.group(wd, 1400, 1000, Time=t_now, Direction=gi_t.outputs["Wind Direction"], Speed=gi_t.outputs["Wind Speed"], Gustiness=gi_t.outputs["Gustiness"],
                **{"Gust Rate": gi_t.outputs["Gust Rate"], "Turbulence": gi_t.outputs["Turbulence"], "Turbulence Scale": gi_t.outputs["Turbulence Scale"],
                   "Flutter": gi_t.outputs["Flutter"], "Seed": gi_t.outputs["Seed"], "Ramp": gi_t.outputs["Wind Ramp"]})
P = cw.node("GeometryNodeInputPosition", 1400, 200).outputs[0]
Pp = cw.named("cloth_prev", 'FLOAT_VECTOR', 1400, 50)
v = cw.vmath('SUBTRACT', P, Pp, 1650, 100)                                           # movement over the last step
vel = cw.vmath('SCALE', v, None, 1850, 100, scale=cw.math('DIVIDE', 1.0, dt, 1650, -50))
rel = cw.vmath('SUBTRACT', wind.outputs["Wind"], vel, 2050, 600)                      # wind relative to the cloth
nrm = cw.node("GeometryNodeInputNormal", 2050, 350).outputs["Normal"]
push = cw.vmath('SCALE', nrm, None, 2450, 550, scale=cw.math('MULTIPLY', cw.vmath('DOT_PRODUCT', nrm, rel, 2250, 450), gi_t.outputs["Lightness"], 2300, 350))
drag = cw.vmath('SCALE', rel, None, 2450, 750, scale=cw.math('MULTIPLY', gi_t.outputs["Lightness"], 0.1, 2250, 750))
air = cw.vmath('SCALE', cw.vmath('ADD', push, drag, 2650, 600), None, 2850, 600,
               scale=cw.math('DIVIDE', 1.0, cw.named("cloth_mass", 'FLOAT', 2650, 400), 2850, 400))               # a heavier hem is pushed less
acc = cw.vmath('ADD', air, cw.combine(0, 0, cw.math('MULTIPLY', gi_t.outputs["Gravity"], -1.0, 2850, 200), 3000, 200), 3050, 450)
keep = cw.math('EXPONENT', cw.math('MULTIPLY', cw.math('MULTIPLY', gi_t.outputs["Damping"], dt, 2700, -100), -1.0, 2850, -100), None, 3000, -100)
nxt = cw.vmath('ADD', cw.vmath('ADD', P, cw.vmath('SCALE', v, None, 3150, 100, scale=keep), 3300, 150),
               cw.vmath('SCALE', acc, None, 3300, 450, scale=cw.math('MULTIPLY', dt, dt, 3150, 650)), 3450, 250)   # Verlet step
nxt = cw.switch('VECTOR', cw.named("cloth_pin", 'BOOLEAN', 3300, -100), nxt, cw.named("cloth_rest", 'FLOAT_VECTOR', 3300, -250), 3600, 150)
g2 = cw.store(ri.outputs["Geometry"], "cloth_next", nxt, 'FLOAT_VECTOR', 3750, 300)      # work out the new positions first,
g2 = cw.store(g2, "cloth_prev", cw.node("GeometryNodeInputPosition", 3750, 100).outputs[0], 'FLOAT_VECTOR', 3950, 300)  # then remember the old ones,
mv = cw.node("GeometryNodeSetPosition", 4150, 300)                                      # then move
cw.link(g2, mv.inputs["Geometry"]); cw.link(cw.named("cloth_next", 'FLOAT_VECTOR', 3950, 100), mv.inputs["Position"])
si = cw.node("GeometryNodeRepeatInput", 4300, -300, label="Solver Iterations"); so = cw.node("GeometryNodeRepeatOutput", 4700, -300); si.pair_with_output(so)
cw.link(gi_t.outputs["Solver Iterations"], si.inputs["Iterations"]); cw.link(mv.outputs[0], si.inputs["Geometry"])
solve = cw.group(sv, 4500, -300)
cw.link(si.outputs["Geometry"], solve.inputs["Geometry"]); cw.link(solve.outputs["Geometry"], so.inputs["Geometry"])
pc_ = cw.separate(cw.node("GeometryNodeInputPosition", 4800, -650).outputs[0], 4950, -650)
col = cw.node("GeometryNodeSetPosition", 5150, -300, label="Wall")
cw.link(so.outputs["Geometry"], col.inputs["Geometry"]); cw.link(gi_t.outputs["Wall Collision"], col.inputs["Selection"])
cw.link(cw.combine(pc_[0], cw.math('MAXIMUM', pc_[1], cw.math('MULTIPLY', gi_t.outputs["Wall Offset"], -1.0, 4950, -850), 5100, -700), pc_[2], 5150, -600), col.inputs["Position"])
pc2 = cw.separate(cw.node("GeometryNodeInputPosition", 5150, -900).outputs[0], 5300, -900)
flo = cw.node("GeometryNodeSetPosition", 5400, -300, label="Floor")
cw.link(col.outputs[0], flo.inputs["Geometry"]); cw.link(gi_t.outputs["Floor Collision"], flo.inputs["Selection"])
cw.link(cw.combine(pc2[0], pc2[1], cw.math('MAXIMUM', pc2[2], cw.math('SUBTRACT', 0.004, gi_t.outputs["Floor Drop"], 5300, -1100), 5450, -950), 5500, -800), flo.inputs["Position"])
cw.link(flo.outputs[0], ro.inputs["Geometry"])
cw.unframe()

# 5 output
cw.framed("5 | Clean up and shade the fabric", (0.3, 0.25, 0.35))
rm = cw.node("GeometryNodeRemoveAttribute", 5850, 300); cw.link(ro.outputs["Geometry"], rm.inputs["Geometry"])
rm.inputs["Pattern Mode"].default_value = 'Wildcard'; rm.inputs["Name"].default_value = "cloth_*"
sub = cw.node("GeometryNodeSubdivisionSurface", 6050, 300); cw.link(rm.outputs[0], sub.inputs["Mesh"]); cw.link(gi_t.outputs["Smoothing"], sub.inputs["Level"])
sm = cw.node("GeometryNodeSetShadeSmooth", 6250, 300); cw.link(sub.outputs[0], sm.inputs["Mesh"])
fab = cw.node("GeometryNodeSetMaterial", 6450, 300); cw.link(sm.outputs[0], fab.inputs["Geometry"]); cw.link(gi_t.outputs["Fabric Material"], fab.inputs["Material"])
cw.unframe()

# 6 hardware
cw.framed("6 | Rod, finials and a ring at each gather", (0.3, 0.3, 0.3))
Wh, Ph, Nh = gi_h.outputs["Panel Width"], gi_h.outputs["Pleats"], gi_h.outputs["Panels"]
sph = cw.math('ADD', Wh, gi_h.outputs["Gap"], 6300, -1500)
L = cw.math('ADD', cw.math('SUBTRACT', cw.math('MULTIPLY', Nh, sph, 6450, -1500), gi_h.outputs["Gap"], 6600, -1500), 0.3, 6750, -1500)
zrod = cw.math('ADD', cw.math('SUBTRACT', cw.math('MULTIPLY', gi_h.outputs["Ring Radius"], 2.0, 6450, -1700), gi_h.outputs["Rod Radius"], 6600, -1700), 0.004, 6750, -1700)
hl = cw.math('MULTIPLY', L, 0.5, 6900, -1500)
rodc = cw.node("GeometryNodeCurvePrimitiveLine", 7100, -1300)
cw.link(cw.combine(cw.math('MULTIPLY', hl, -1.0, 7000, -1650), 0, zrod, 7100, -1650), rodc.inputs["Start"]); cw.link(cw.combine(hl, 0, zrod, 7100, -1800), rodc.inputs["End"])
prof = cw.node("GeometryNodeCurvePrimitiveCircle", 7100, -1950); prof.inputs["Resolution"].default_value = 20; cw.link(gi_h.outputs["Rod Radius"], prof.inputs["Radius"])
rod = cw.node("GeometryNodeCurveToMesh", 7350, -1300); cw.link(rodc.outputs[0], rod.inputs["Curve"]); cw.link(prof.outputs["Curve"], rod.inputs["Profile Curve"]); rod.inputs["Fill Caps"].default_value = True
ends = cw.node("GeometryNodeMeshLine", 7350, -1600, label="Rod ends"); ends.inputs["Count"].default_value = 2
cw.link(cw.combine(cw.math('MULTIPLY', hl, -1.0, 7200, -1750), 0, zrod, 7350, -1800), ends.inputs["Start Location"]); cw.link(cw.combine(L, 0, 0, 7350, -1950), ends.inputs["Offset"])
ball = cw.node("GeometryNodeMeshUVSphere", 7350, -2100); ball.inputs["Segments"].default_value = 24; ball.inputs["Rings"].default_value = 12
cw.link(cw.math('MULTIPLY', gi_h.outputs["Rod Radius"], 2.2, 7200, -2250), ball.inputs["Radius"])
fin = cw.node("GeometryNodeInstanceOnPoints", 7600, -1600); cw.link(ends.outputs[0], fin.inputs["Points"]); cw.link(ball.outputs["Mesh"], fin.inputs["Instance"])
nper = cw.imath('ADD', Ph, 1, 6450, -2400)
rpts = cw.node("GeometryNodeMeshLine", 6900, -2300, label="Ring points"); cw.link(cw.imath('MULTIPLY', Nh, nper, 6650, -2400), rpts.inputs["Count"])
ridx = cw.node("GeometryNodeInputIndex", 6450, -2600).outputs[0]
pan = cw.imath('DIVIDE_FLOOR', ridx, nper, 6650, -2600); kk = cw.imath('FLOORED_MODULO', ridx, nper, 6650, -2750)
rx = cw.math('ADD', cw.math('MULTIPLY', cw.math('SUBTRACT', pan, cw.math('MULTIPLY', cw.math('SUBTRACT', Nh, 1, 6650, -2900), 0.5, 6800, -2900), 6950, -2650), sph, 7100, -2650),
             cw.math('MULTIPLY', cw.math('SUBTRACT', cw.math('DIVIDE', kk, Ph, 6800, -2750), 0.5, 6950, -2800), Wh, 7100, -2800), 7250, -2700)
zc = cw.math('SUBTRACT', zrod, cw.math('SUBTRACT', gi_h.outputs["Ring Radius"], gi_h.outputs["Rod Radius"], 7100, -2950), 7250, -2950)
rset = cw.node("GeometryNodeSetPosition", 7400, -2300); cw.link(rpts.outputs[0], rset.inputs["Geometry"]); cw.link(cw.combine(rx, 0, zc, 7400, -2700), rset.inputs["Position"])
rc = cw.node("GeometryNodeCurvePrimitiveCircle", 7400, -2900); rc.inputs["Resolution"].default_value = 24; cw.link(gi_h.outputs["Ring Radius"], rc.inputs["Radius"])
wire = cw.node("GeometryNodeCurvePrimitiveCircle", 7400, -3100); wire.inputs["Resolution"].default_value = 8; wire.inputs["Radius"].default_value = 0.0028
ring = cw.node("GeometryNodeCurveToMesh", 7600, -2900); cw.link(rc.outputs["Curve"], ring.inputs["Curve"]); cw.link(wire.outputs["Curve"], ring.inputs["Profile Curve"])
rtr = cw.node("GeometryNodeTransform", 7800, -2900); cw.link(ring.outputs[0], rtr.inputs["Geometry"]); rtr.inputs["Rotation"].default_value = (0, math.radians(90), 0)
rings = cw.node("GeometryNodeInstanceOnPoints", 8000, -2300); cw.link(rset.outputs[0], rings.inputs["Points"]); cw.link(rtr.outputs[0], rings.inputs["Instance"])
hj = cw.node("GeometryNodeJoinGeometry", 8200, -1600)
for s_ in (rings.outputs[0], fin.outputs[0], rod.outputs[0]): cw.link(s_, hj.inputs[0])
hr = cw.node("GeometryNodeRealizeInstances", 8400, -1600); cw.link(hj.outputs[0], hr.inputs["Geometry"])
hs = cw.node("GeometryNodeSetShadeSmooth", 8600, -1600); cw.link(hr.outputs[0], hs.inputs["Mesh"])
hm = cw.node("GeometryNodeSetMaterial", 8800, -1600); cw.link(hs.outputs[0], hm.inputs["Geometry"]); cw.link(gi_h.outputs["Hardware Material"], hm.inputs["Material"])
hsw = cw.switch('GEOMETRY', gi_h.outputs["Rod and Rings"], None, hm.outputs[0], 9000, -1300)
cw.unframe()
join = cw.node("GeometryNodeJoinGeometry", 9200, 300); cw.link(fab.outputs[0], join.inputs[0]); cw.link(hsw, join.inputs[0])
go = cw.node("NodeGroupOutput", 9400, 300); cw.link(join.outputs[0], go.inputs["Geometry"])

# ================================================================== materials
def mat(name, viewport=(0.8, 0.8, 0.8, 1.0)):
    m = bpy.data.materials.new(name); m.diffuse_color = viewport
    if m.node_tree is None: m.use_nodes = True
    for n in list(m.node_tree.nodes): m.node_tree.nodes.remove(n)
    out = m.node_tree.nodes.new("ShaderNodeOutputMaterial"); out.location = (1200, 0)
    return m, m.node_tree.nodes, m.node_tree.links, out
def bsdf(N, x, y, color, rough, **kw):
    b = N.new("ShaderNodeBsdfPrincipled"); b.location = (x, y)
    b.inputs["Base Color"].default_value = (*color, 1) if len(color) == 3 else color; b.inputs["Roughness"].default_value = rough
    for k, v in kw.items(): b.inputs[k].default_value = v
    return b
def simple(name, color, rough, **kw):
    m, N, L, out = mat(name, (*color, 1)); b = bsdf(N, 800, 0, color, rough, **kw); L.new(b.outputs[0], out.inputs[0]); return m

# voile: sheer white weave. It reads denser where the fabric turns edge-on to the eye (as real sheers do), at the
# doubled hem and heading, and glows where light comes through it.
M_voile, N, L, out = mat("Voile", (0.95, 0.95, 0.93, 1.0))
tc = N.new("ShaderNodeUVMap"); tc.location = (-1200, -300); tc.uv_map = "UVMap"
sx_ = N.new("ShaderNodeSeparateXYZ"); sx_.location = (-1000, -300); L.new(tc.outputs[0], sx_.inputs[0])
lw = N.new("ShaderNodeLayerWeight"); lw.location = (-1000, 100); lw.inputs["Blend"].default_value = 0.4
facing = N.new("ShaderNodeMapRange"); facing.location = (-800, 100); facing.label = "Denser edge-on"
L.new(lw.outputs["Facing"], facing.inputs["Value"]); facing.inputs["To Min"].default_value = 0.32; facing.inputs["To Max"].default_value = 0.95
facing.interpolation_type = 'SMOOTHSTEP'
hem = N.new("ShaderNodeMath"); hem.location = (-800, -250); hem.operation = 'LESS_THAN'; hem.inputs[1].default_value = 0.035; L.new(sx_.outputs[1], hem.inputs[0]); hem.label = "Hem"
head = N.new("ShaderNodeMath"); head.location = (-800, -400); head.operation = 'GREATER_THAN'; head.inputs[1].default_value = 0.975; L.new(sx_.outputs[1], head.inputs[0]); head.label = "Heading"
band = N.new("ShaderNodeMath"); band.location = (-600, -300); band.operation = 'MAXIMUM'; L.new(hem.outputs[0], band.inputs[0]); L.new(head.outputs[0], band.inputs[1])
slub = N.new("ShaderNodeTexNoise"); slub.location = (-1000, -600); slub.label = "Slub (uneven yarn)"
mp = N.new("ShaderNodeMapping"); mp.location = (-1200, -600); mp.inputs["Scale"].default_value = (3.0, 90.0, 1.0); L.new(tc.outputs[0], mp.inputs["Vector"])
L.new(mp.outputs[0], slub.inputs["Vector"]); slub.inputs["Scale"].default_value = 4.0; slub.inputs["Detail"].default_value = 1.0
slubv = N.new("ShaderNodeMapRange"); slubv.location = (-800, -600); L.new(slub.outputs["Factor"], slubv.inputs["Value"])
slubv.inputs["From Min"].default_value = 0.3; slubv.inputs["From Max"].default_value = 0.7; slubv.inputs["To Min"].default_value = -0.06; slubv.inputs["To Max"].default_value = 0.06
op1 = N.new("ShaderNodeMath"); op1.location = (-600, 100); op1.operation = 'ADD'; L.new(facing.outputs["Result"], op1.inputs[0]); L.new(slubv.outputs["Result"], op1.inputs[1])
opac = N.new("ShaderNodeMix"); opac.location = (-400, 0); opac.data_type = 'FLOAT'; opac.label = "Opacity"
L.new(band.outputs[0], opac.inputs["Factor"]); L.new(op1.outputs[0], opac.inputs["A"]); opac.inputs["B"].default_value = 0.85
cloth = bsdf(N, 200, 400, (0.93, 0.93, 0.91), 0.62, **{"Sheen Weight": 0.8, "Sheen Roughness": 0.35})
trn = N.new("ShaderNodeBsdfTranslucent"); trn.location = (200, 0); trn.inputs["Color"].default_value = (0.97, 0.96, 0.93, 1)
fm = N.new("ShaderNodeMixShader"); fm.location = (500, 200); fm.inputs[0].default_value = 0.5; L.new(cloth.outputs[0], fm.inputs[1]); L.new(trn.outputs[0], fm.inputs[2])
tp = N.new("ShaderNodeBsdfTransparent"); tp.location = (500, -100)
fin_ = N.new("ShaderNodeMixShader"); fin_.location = (850, 0)
L.new(opac.outputs["Result"], fin_.inputs[0]); L.new(tp.outputs[0], fin_.inputs[1]); L.new(fm.outputs[0], fin_.inputs[2]); L.new(fin_.outputs[0], out.inputs[0])

M_brass = simple("Antique Brass", (0.42, 0.30, 0.16), 0.32, Metallic=1.0)

def plaster():
    m, N, L, out = mat("Lime Plaster", (0.86, 0.84, 0.79, 1))
    nz = N.new("ShaderNodeTexNoise"); nz.location = (0, -300); nz.inputs["Scale"].default_value = 14.0; nz.inputs["Detail"].default_value = 6.0
    bump = N.new("ShaderNodeBump"); bump.location = (400, -300); bump.inputs["Strength"].default_value = 0.08; L.new(nz.outputs["Factor"], bump.inputs["Height"])
    b = bsdf(N, 800, 0, (0.86, 0.84, 0.79), 0.9); L.new(bump.outputs[0], b.inputs["Normal"]); L.new(b.outputs[0], out.inputs[0]); return m
M_plaster = plaster()
M_paint = simple("White Paint", (0.88, 0.88, 0.86), 0.45)

def tiles():
    m, N, L, out = mat("Terracotta Tiles", (0.55, 0.32, 0.2, 1))
    tc = N.new("ShaderNodeTexCoord"); tc.location = (-600, 0)
    br = N.new("ShaderNodeTexBrick"); br.location = (-300, 0); L.new(tc.outputs["Object"], br.inputs["Vector"])
    br.offset = 0.0; br.inputs["Scale"].default_value = 1.0; br.inputs["Brick Width"].default_value = 0.4; br.inputs["Row Height"].default_value = 0.4
    br.inputs["Mortar Size"].default_value = 0.006
    br.inputs["Color1"].default_value = (0.50, 0.26, 0.15, 1); br.inputs["Color2"].default_value = (0.58, 0.33, 0.2, 1); br.inputs["Mortar"].default_value = (0.62, 0.58, 0.52, 1)
    bump = N.new("ShaderNodeBump"); bump.location = (300, -300); bump.inputs["Strength"].default_value = 0.3; bump.invert = True; L.new(br.outputs["Fac"], bump.inputs["Height"])
    b = bsdf(N, 800, 0, (0.5, 0.3, 0.2), 0.35); L.new(br.outputs["Color"], b.inputs["Base Color"]); L.new(bump.outputs[0], b.inputs["Normal"])
    L.new(b.outputs[0], out.inputs[0]); return m
M_tiles = tiles()

def foliage():
    m, N, L, out = mat("Foliage", (0.08, 0.2, 0.05, 1))
    tc = N.new("ShaderNodeTexCoord"); tc.location = (-900, 0)
    vo = N.new("ShaderNodeTexVoronoi"); vo.location = (-600, 0); vo.inputs["Scale"].default_value = 22.0; L.new(tc.outputs["Object"], vo.inputs["Vector"])
    nz = N.new("ShaderNodeTexNoise"); nz.location = (-600, -300); nz.inputs["Scale"].default_value = 1.5; L.new(tc.outputs["Object"], nz.inputs["Vector"])
    cr = N.new("ShaderNodeValToRGB"); cr.location = (-300, -300); L.new(nz.outputs["Factor"], cr.inputs[0])
    cr.color_ramp.elements[0].position = 0.35; cr.color_ramp.elements[0].color = (0.015, 0.06, 0.012, 1)
    cr.color_ramp.elements[1].position = 0.7; cr.color_ramp.elements[1].color = (0.12, 0.26, 0.03, 1)
    mx = N.new("ShaderNodeMix"); mx.location = (0, -200); mx.data_type = 'RGBA'; mx.blend_type = 'MULTIPLY'; mx.inputs["Factor"].default_value = 0.6
    L.new(cr.outputs[0], mx.inputs["A"]); L.new(vo.outputs["Distance"], mx.inputs["B"])
    bump = N.new("ShaderNodeBump"); bump.location = (300, -400); bump.inputs["Strength"].default_value = 0.6; L.new(vo.outputs["Distance"], bump.inputs["Height"])
    b = bsdf(N, 600, 0, (0.1, 0.2, 0.05), 0.55); L.new(mx.outputs["Result"], b.inputs["Base Color"]); L.new(bump.outputs[0], b.inputs["Normal"])
    tr_ = N.new("ShaderNodeBsdfTranslucent"); tr_.location = (600, -300); L.new(cr.outputs[0], tr_.inputs["Color"])
    ms = N.new("ShaderNodeMixShader"); ms.location = (950, 0); ms.inputs[0].default_value = 0.25; L.new(b.outputs[0], ms.inputs[1]); L.new(tr_.outputs[0], ms.inputs[2])
    L.new(ms.outputs[0], out.inputs[0]); return m
M_leaf = foliage()
M_grass = simple("Lawn", (0.09, 0.16, 0.04), 0.8)
M_trunk = simple("Palm Trunk", (0.13, 0.105, 0.08), 0.85)

# ================================================================== scene: a veranda opening onto a garden
import bmesh, random
from mathutils import Vector, Matrix, noise
random.seed(7)
sc = bpy.context.scene; sc.name = "Veranda"; sc.unit_settings.system = 'METRIC'
def coll(name):
    c = bpy.data.collections.new(name); sc.collection.children.link(c); return c
C_room, C_out = coll("Veranda"), coll("Garden")
def add(name, me, c, mt=None):
    if mt: me.materials.append(mt)
    o = bpy.data.objects.new(name, me); c.objects.link(o); return o
def boxmesh(name, lo, hi):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts: v.co = Vector([l + (h - l) * (c + 0.5) for c, l, h in zip(v.co, lo, hi)])
    me = bpy.data.meshes.new(name); bm.to_mesh(me); bm.free(); return me
def box(name, lo, hi, mt, c=None): return add(name, boxmesh(name, lo, hi), c or C_room, mt)

# walls with arched openings (cut with booleans, then baked)
def arch_wall(name, lo, hi, axis, centre, radius, spring):
    w_ = box(name, lo, hi, M_plaster); cuts = []
    if axis == 'Y':     # wall facing +Y; opening centred at x = centre
        cuts.append(box("cut", (centre - radius, lo[1] - 0.2, -0.2), (centre + radius, hi[1] + 0.2, spring), M_plaster))
        loc, rot = (centre, (lo[1] + hi[1]) / 2, spring), (math.radians(90), 0, 0)
    else:               # wall facing +X; opening centred at y = centre
        cuts.append(box("cut", (lo[0] - 0.2, centre - radius, -0.2), (hi[0] + 0.2, centre + radius, spring), M_plaster))
        loc, rot = ((lo[0] + hi[0]) / 2, centre, spring), (0, math.radians(90), 0)
    bm_ = bmesh.new(); bmesh.ops.create_cone(bm_, cap_ends=True, segments=96, radius1=radius, radius2=radius, depth=1.0)
    cm_ = bpy.data.meshes.new("cut"); bm_.to_mesh(cm_); bm_.free(); c2 = add("cut", cm_, C_room); c2.location = loc; c2.rotation_euler = rot; cuts.append(c2)
    for ct in cuts:
        b_ = w_.modifiers.new("cut", "BOOLEAN"); b_.operation = 'DIFFERENCE'; b_.solver = 'EXACT'; b_.object = ct
    dg_ = bpy.context.evaluated_depsgraph_get(); baked = bpy.data.meshes.new_from_object(w_.evaluated_get(dg_))
    w_.modifiers.clear(); old = w_.data; w_.data = baked; bpy.data.meshes.remove(old)
    for ct in cuts:
        me_ = ct.data; bpy.data.objects.remove(ct); bpy.data.meshes.remove(me_)
    return w_
WY0, WY1 = -0.32, -0.12
arch_wall("Wall", (-3.9, WY0, 0.0), (8.0, WY1, 3.1), 'Y', 0.0, 1.1, 1.6)
arch_wall("Side wall", (-3.9, WY0, 0.0), (-3.7, 6.0, 3.1), 'X', 2.0, 0.95, 1.5)
box("Ceiling", (-3.9, WY0, 3.1), (8.0, 6.0, 3.25), M_paint)
for i, yb in enumerate((0.7, 1.9, 3.1, 4.3)): box(f"Beam {i + 1}", (-3.7, yb, 2.96), (8.0, yb + 0.16, 3.1), M_paint)
box("Floor", (-3.9, -1.35, -0.03), (8.0, 6.0, 0.0), M_tiles)
box("House wall", (-3.9, 5.8, 0.0), (8.0, 6.0, 3.1), M_plaster)      # behind the camera: light only comes in through the arches
box("End wall", (7.8, WY0, 0.0), (8.0, 6.0, 3.1), M_plaster)
box("Step", (-4.0, -1.6, -0.25), (8.0, -1.35, -0.03), M_paint)
# balustrade along the edge of the outer terrace
RY = -1.15
box("Handrail", (-4.0, RY - 0.06, 0.88), (8.0, RY + 0.06, 0.95), M_paint)
box("Base rail", (-4.0, RY - 0.05, 0.0), (8.0, RY + 0.05, 0.1), M_paint)
x = -3.9
while x < 7.95:
    box("Baluster", (x - 0.02, RY - 0.02, 0.1), (x + 0.02, RY + 0.02, 0.88), M_paint); x += 0.12
for xp in (-3.0, 0.0, 3.0, 6.0): box("Post", (xp - 0.06, RY - 0.06, 0.0), (xp + 0.06, RY + 0.06, 1.0), M_paint)
# garden: lawn, shrubs and palms, out of focus behind the curtains
box("Lawn", (-30, -40, -0.6), (30, -1.6, -0.25), M_grass, C_out)
box("Lawn side", (-30, -1.6, -0.6), (-4.0, 20, -0.25), M_grass, C_out)
bm = bmesh.new()
def blob(c, r, squash=0.8, sub=4):
    t = bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=1.0)
    for v in t["verts"]:
        d = v.co.normalized(); n = noise.fractal(d * 1.4 + Vector(c) * 0.37, 0.7, 2.1, 5)
        v.co = Vector(c) + Vector((d.x * r, d.y * r, d.z * r * squash)) * (1.0 + 0.28 * n)
spots = [(random.uniform(-9.0, 9.0), -random.uniform(2.2, 16.0)) for _ in range(75)] + [(-random.uniform(4.8, 12.0), random.uniform(-1.0, 8.0)) for _ in range(25)]
for x_, y in spots:
    r = random.uniform(0.6, 1.5) * (1 + max(-y, abs(x_) - 4, 0) / 14)
    blob((x_, y, -0.3 + r * 0.55), r)
leaves = bmesh.new()
def palm(base, h, lean):
    top = Vector(base) + Vector((lean[0], lean[1], h))
    for f in range(16):
        az = 2 * math.pi * f / 16 + random.uniform(-0.25, 0.25); el = random.uniform(-0.1, 0.55); Lf = random.uniform(1.9, 2.8)
        dh = Vector((math.cos(az), math.sin(az), 0.0))
        pts = [top + dh * (Lf * s_ * math.cos(el)) + Vector((0, 0, Lf * (math.sin(el) * s_ - 0.55 * s_ * s_))) for s_ in [i / 34 for i in range(35)]]
        for i in range(1, 34):
            tng = (pts[i + 1] - pts[i - 1]).normalized(); side = tng.cross(Vector((0, 0, 1))).normalized()
            ln = 0.08 + 0.6 * math.sin(math.pi * i / 34) ** 0.7
            for sgn in (-1, 1):
                dirl = (side * sgn * 0.8 + tng * 0.45 + Vector((0, 0, -0.35))).normalized()
                a = pts[i]; b = a + dirl * ln; wv = tng * 0.05
                vs = [leaves.verts.new(q) for q in (a - wv, a + wv, b + wv * 0.3, b - wv * 0.3)]; leaves.faces.new(vs)
    t = bmesh.ops.create_cone(leaves, cap_ends=False, segments=12, radius1=0.2, radius2=0.13, depth=h)
    for f_ in {f_ for v in t["verts"] for f_ in v.link_faces}: f_.material_index = 1          # trunk
    for v in t["verts"]:
        k = (v.co.z + h / 2) / h; v.co = Vector(base) + Vector((v.co.x + lean[0] * k * k, v.co.y + lean[1] * k * k, v.co.z + h / 2))
for i in range(11):
    x_, y = random.uniform(-9, 9), -random.uniform(4.0, 15.0)
    palm((x_, y, -0.3), random.uniform(5.0, 8.0), (random.uniform(-1.8, 1.8), random.uniform(-0.8, 0.8)))
for i in range(4):
    palm((-random.uniform(6.0, 11.0), random.uniform(0.0, 7.0), -0.3), random.uniform(5.0, 7.5), (random.uniform(-0.6, 0.6), random.uniform(-0.6, 0.6)))
add("Garden foliage", bpy.data.meshes.new("Garden foliage"), C_out, M_leaf)
fol = bpy.data.objects["Garden foliage"]; bm.to_mesh(fol.data); bm.free()
fol.data.shade_smooth() if hasattr(fol.data, "shade_smooth") else [setattr(p_, "use_smooth", True) for p_ in fol.data.polygons]
add("Palms", bpy.data.meshes.new("Palms"), C_out, M_leaf)
pl = bpy.data.objects["Palms"]; leaves.to_mesh(pl.data); leaves.free(); pl.data.materials.append(M_trunk)
random.seed(7)

# the curtain
cur = bpy.data.objects.new("Curtain", bpy.data.meshes.new("Curtain")); sc.collection.objects.link(cur)
cur.location = (0, 0.04, 2.8)
mod = cur.modifiers.new("Cloth | Wind Curtain", "NODES"); mod.node_group = ng
mid = {s.name: s.identifier for s in ng.interface.items_tree if getattr(s, "in_out", None) == 'INPUT'}
getattr(mod.properties.inputs, mid["Fabric Material"]).value = M_voile
getattr(mod.properties.inputs, mid["Hardware Material"]).value = M_brass

# light: daylight sky, and a low sun beyond the opening that backlights the voile
w = bpy.data.worlds.new("Daylight"); sc.world = w
if w.node_tree is None: w.use_nodes = True
WN, WL = w.node_tree.nodes, w.node_tree.links
for n in list(WN): WN.remove(n)
sky = WN.new("ShaderNodeTexSky"); sky.sky_type = 'MULTIPLE_SCATTERING' if 'MULTIPLE_SCATTERING' in [e.identifier for e in sky.bl_rna.properties['sky_type'].enum_items] else sky.sky_type
SUN_DIR = Vector((-0.35, -0.55, -0.76)).normalized()   # direction the sunlight travels: over the roof onto the garden, so the curtains are in shade
for k, v in (("sun_disc", False), ("sun_elevation", math.asin(-SUN_DIR.z)), ("sun_rotation", math.atan2(-SUN_DIR.x, -SUN_DIR.y)), ("air_density", 1.2), ("aerosol_density", 1.5)):
    if hasattr(sky, k): setattr(sky, k, v)
bgn = WN.new("ShaderNodeBackground"); bgn.inputs["Strength"].default_value = 0.6; WL.new(sky.outputs[0], bgn.inputs[0])
wo = WN.new("ShaderNodeOutputWorld"); WL.new(bgn.outputs[0], wo.inputs[0])
sun = bpy.data.lights.new("Sun", 'SUN'); sun.energy = 5.0; sun.angle = math.radians(1.5); sun.color = (1.0, 0.95, 0.88)
so_ = bpy.data.objects.new("Sun", sun); sc.collection.objects.link(so_); so_.rotation_euler = SUN_DIR.to_track_quat('-Z', 'Y').to_euler()
cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera")); sc.collection.objects.link(cam); sc.camera = cam
cam.data.lens = 22; cam.location = (1.15, 3.0, 1.32)
target = Vector((0.15, -0.3, 1.78))
cam.rotation_euler = (target - cam.location).to_track_quat('-Z', 'Y').to_euler()
cam.data.dof.use_dof = True; cam.data.dof.focus_distance = (Vector((0.0, 0.3, 1.7)) - cam.location).length; cam.data.dof.aperture_fstop = 2.2
sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
sc.render.engine = 'CYCLES'; sc.cycles.samples = 128; sc.cycles.use_denoising = True; sc.cycles.adaptive_threshold = 0.02
sc.cycles.max_bounces = 8; sc.cycles.transparent_max_bounces = 32; sc.cycles.glossy_bounces = 3
sc.view_settings.exposure = 0.7
if hasattr(sc.view_settings, "use_white_balance"):
    sc.view_settings.use_white_balance = True; sc.view_settings.white_balance_temperature = 7000.0   # warm up the skylight a touch
for look in ("AgX - Medium High Contrast", "Medium High Contrast"):
    try: sc.view_settings.look = look; break
    except TypeError: pass
sc.frame_start, sc.frame_end = 1, 1

# open on the curtain with its modifier panel showing
bpy.context.view_layer.update()
for o in sc.objects:
    if o is not None: o.select_set(False)
cur.select_set(True); bpy.context.view_layer.objects.active = cur
for scr in bpy.data.screens:
    for area in scr.areas:
        if area.type == 'PROPERTIES':
            try: area.spaces[0].context = 'MODIFIER'
            except Exception: pass
bpy.ops.wm.save_as_mainfile(filepath=OUT, compress=True)
print("SAVED", OUT, "| node groups:", [g.name for g in bpy.data.node_groups], "| inputs:", list(mid))
