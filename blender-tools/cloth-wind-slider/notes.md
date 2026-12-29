# Cloth Wind Slider

A geometry-nodes cloth tool for sheer curtain panels blowing in from a veranda. It has its own **Time** slider on the
modifier, so it never uses the scene frame: drag Time and the curtains blow, stream and settle.

The scene is a veranda:
- an arched opening onto a garden, with a balustrade and palms beyond
- daylight from the sky
- two floor-length voile panels on a brass rod with rings

## Use it

1. Open `cloth_wind_slider.blend`. It was built and tested in Blender 5.2; use 5.2 or later.
2. Select **Curtain**. Its modifier, **Cloth | Wind Curtain**, is in the Properties editor under the Modifier (wrench) tab.
3. Drag **Time**, in seconds since the wind started. F12 renders whatever Time is set to (Cycles).

Each change re-runs the cloth from rest up to that Time. So the same Time always gives the same cloth, whichever way
you drag and whatever frame the timeline is on.

The cost grows with Time. On the 4-core cloud machine, with the shipped settings (2 panels of 48 × 76 points, 3 solver
passes, 30 steps per second):

| Time | Update |
|---|---|
| 1 s | 0.4 s |
| 3 s | 1.1 s |
| 4 s | 1.4 s |
| 6 s | 2.2 s |
| 10 s | 3.7 s |

A desktop with more cores will usually be quicker. To scrub faster, lower **Steps per Second** (Quality panel) or
Columns/Rows. **Smoothing** costs almost nothing, because it runs after the simulation.

To animate it, keyframe Time, or give it the driver `frame / fps`. Every frame is then worked out from rest.

## Inputs

| Panel | Input | What it does |
|---|---|---|
| | **Time** | Seconds of wind to simulate (opens at 4.5 s, mid-gust) |
| Curtain | Panels, Panel Width, Gap | How many panels hang along the rod, the width each takes up gathered, and the space between them |
| | Height | Drop from the rod. The panels hang down from the object origin |
| | Columns, Rows | Points across and down each panel (48 × 76). Higher is finer and slower |
| | Pleats, Pleat Depth | Gathers per panel, one between each pair of rings. They ease out and spread a little toward the hem |
| | Hem Weight | How much heavier the hem is, so the wind lifts it less |
| Wind | Wind Direction | In object space: +Y is into the room, +X is along the rod. The default blows the panels sideways and in |
| | Wind Speed, Gustiness, Gust Rate | A breeze that rises and falls over time |
| | Turbulence, Turbulence Scale | Swirl that varies across the cloth |
| | Flutter | Fine, quick ripples on top |
| | Wind Ramp | Seconds for the wind to ease in from still air |
| | Seed | A different gust pattern |
| Fabric | Lightness | How hard the air pushes the fabric: high for voile, low for a heavy drape |
| | Gravity, Damping | Damping is drag on the cloth's own motion, per second |
| | Stiffness, Shear, Bending | Resistance to stretching, skewing and folding. Low Bending gives fine soft folds |
| Collision | Wall Collision, Wall Offset | A flat wall behind the rod the cloth can't pass through |
| | Floor Collision, Floor Drop | The floor, this far below the origin |
| Rod and Rings | Rod and Rings, Rod Radius, Ring Radius | A rod, ball finials and a ring at every gather. These follow the panel settings |
| Quality | Steps per Second (30), Solver Iterations (3) | Accuracy against speed. 60 × 2 makes the fabric tighter, at about twice the cost |
| | Smoothing (2) | Subdivision of the result |
| Materials | Fabric Material, Hardware Material | Set to *Voile* and *Antique Brass* |

## Demo video

`renders/cloth_slider_demo.mp4` (10 s) shows the cloth in Solid shading while the sliders are dragged:
1. Time goes from 0 to 3 s.
2. Wind Speed goes from 3.5 to 6.5.
3. Lightness goes from 3.0 to 1.4.
4. Time goes on from 3 to 5.5 s.

The cloud Blender has no screen, so the video isn't a screen capture:
- The viewport frames are Workbench renders, the engine behind Solid shading.
- The modifier panel beside them is drawn to match Blender's, showing the actual values that drove each frame.

## How it works

These are node groups, all in the file.

### Cloth | Wind Curtain (the modifier)

1. Builds one panel as a grid, hangs it from the origin and gathers it into pleats.
2. Repeats it along the rod.
3. Pins the top row, makes the hem heavier, and stores the rest shape.
4. Works out the springs and tethers once.
5. Runs a **Repeat Zone** for `floor(Time × Steps per Second)` steps.
6. Smooths and shades the cloth, and adds the rod, finials and rings.

### Each step

1. Wind is evaluated at that step's time.
2. The force is pressure along the normal plus a little drag, relative to the cloth's own velocity. It is divided by
   the point's weight, and gravity is added.
3. A Verlet integration step.
4. *Solver Iterations* passes of the constraint solver.
5. Then the wall and the floor.

### The solver groups

- **Cloth | Spring Setup:** runs once per spring set. It stores each point's partner, the rest length and the weight
  as attributes.
- **Cloth | Solve Constraints:** a position-based solver.
  - Springs: stretch for 4 neighbours, shear for 4 diagonals, and bending for 4 points two apart.
  - These are split into 12 sets in which no two springs share a point, and each set is solved exactly in turn.
  - Then tethers: no point may get farther from its column's ring than it hangs at rest.
- **Cloth | Spring:** the move for one spring.
- **Cloth | Wind:** three noise layers:
  - 1D noise over time for the gusts.
  - 4D noise over position and time for turbulence.
  - A finer, faster 4D layer for the flutter.

  Then a smoothstep ease-in. Its time comes in as a value from the zone, never from the scene.

The modifier makes its own cloth and ignores the mesh of the object it's on. So it can go on any object; move that
object to put the rod where you want it.

### Voile material

It is a sheer weave:
- See-through face-on.
- Denser where a fold turns edge-on to the eye, as real sheers are.
- Doubled at the hem and heading.
- A faint slub runs down the yarn.
- It glows where light comes through it.

## Checked (`check_cloth_slider.py`, output in `check.log`)

- **No node warnings.**
- **Times tested:** 0, 0.5, 1, 2, 3, 4, 6 and 8 s. At all of them:
  - There are no NaNs.
  - The pinned top row stays exactly at the rings.
  - Nothing goes through the wall or the floor.
- **Movement:** the panels are blown up to 1.3 m into the room, and the hems lift by as much as 0.6 m.
- **Stretch:** in the strongest gusts the fabric stretches 4–6.5 % on average. Most of that is in the lower half, and
  the worst single edges reach about 50 %. Doubling the steps (60 × 2) brings the average to about 4 %.
- **Repeatable:** these all give bit-for-bit the same mesh:
  - Time 3 after Time 5
  - Time 3 at scene frame 137
  - Time 3 run a second time

## Limits

- No self-collision. A panel can pass through itself or its neighbour in a hard gust.
- The wall is a flat plane behind the rod. The cloth can't swing out through the opening.
- The solver is a stylised position-based one, tuned to look like voile. It is not Blender's cloth solver, so its
  settings don't carry over one-for-one.

## Rebuild

```bash
blender -b --python build_cloth_slider.py -- cloth_wind_slider.blend
```

```bash
blender -b cloth_wind_slider.blend --python check_cloth_slider.py
```
