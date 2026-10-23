# Shape-edit sweeps

The gate takes about ten minutes and judges a finished pass. Shape work needs
an inner loop of seconds. Measured on a 956k-triangle character, an agent's time
goes mostly to deliberating between attempts, not to Blender, so the loop is
built to cut turns: **one parameterised edit per turn, many variants per call,
one contact sheet to read**.

## The pieces

| Script | Role | Cost |
|---|---|---|
| `check.py` | Render-free pass lines: what moved outside the region, new flips, faces turned past a threshold, new slivers and creases, open-boundary change, self-intersections, distance to a target | 1-4 s |
| `blender_server.py` + `bclient.py` | A resident Blender holding the mesh: vertex writes, gate-camera renders, visibility and projection queries | load 2 s once; a crop 0.04-0.9 s |
| `face_screen.py` | Footprint test, then the gate's tier-1 face score paired against the current best | 0.1 s when unaffected; 6-8 s otherwise |
| `sweep.py` | Runs every variant through the three above; writes `report.json`, `sheet.png` and optionally the best GLB | 5-15 s per variant |
| `meshkit.py` | GLB geometry access and the rig frame, with edits written into the original buffers | load 0.06 s |

## Writing an edit

`EDIT.py` holds one idea with its knobs exposed:

```python
def region(ctx):            # GLB rows the edit may move
    ...
def apply(ctx, **params):   # -> new rig-frame positions for all rows, or {row: xyz}
    ...
```

`ctx` holds:
- `V`, `N`: rig-frame positions and normals, in metres on the 1.75 m character;
- `F`, `UV`;
- `groups`: UV-seam copies;
- `frame`, `mk` (meshkit), `np`;
- `rows`: from `region()`;
- `target`: points, with `--target`;
- `log`: copied into the report.

Never modify `ctx.V`. Return a new array.

`PARAMS.json` is a list of dicts or `{"grid": {"name": [values]}}`. Prefer a
dozen well-spread variants to a few guesses. The point of a call is to map how
the knobs behave.

```bash
uv run scripts/sweep.py run --base BASE.glb --edit EDIT.py --params PARAMS.json --out DIR \
  --evidence STAGE_DIR --config CFG [--target T.npz] [--write-best]
```

`--evidence` points at the gate run being improved. Its sidecars supply the head
cameras, and with `--config` also the face cameras and the score of the current
best. Every crop lines up with the gate's shots: a server render of the evidence
mesh matched the gate's own image on all but 128 of 1,048,576 pixels.

## What a variant goes through

1. **Apply, then sync seams.** Every UV-seam copy of a moved vertex gets the same
   position, so no edit can open a crack. Moves outside `region()` are counted
   and fail the variant.
2. **Render-free checks.** These use `check.py`'s rules and run before any image
   is made. A variant that fails here is not rendered.
3. **Region crops.** The region is projected through each gate head camera, and
   only that window renders, in clay, back-face and studio looks. A 12 mm repair
   is invisible in a whole-head thumbnail.
4. **Visible back faces.** Red pixels in the back-face crops, compared with the
   base. This is the visibility-aware fold check: a sunken, hidden layer may
   legitimately face backwards, and a visible one may not.
5. **Face screen.** Runs with `--config` and `--evidence`. If no edited vertex is
   visible inside the gate's tier-1 face box, the result is UNAFFECTED with no
   render. Otherwise the candidate and the current best are rendered through the
   gate's front camera and its ±2° jitter shots, with identical settings, and
   scored with the gate's own tier-1 pipeline. On a real pair the screen read
   0.1254 → 0.1241 where the full gate read 0.1254 → 0.1242.

The ranking is: render-free PASS first, then the fewest new visible back-face
pixels, then the face verdict (BETTER, SAME/UNAFFECTED, WORSE), then the target
fraction. `report.json` keeps every number, so the agent can rank differently.

## Pass lines and rules

`check.py` defaults:
- no new flips, and no new faces turned past 60°;
- no new slivers under 2°, and no new creases over 60°;
- no new open boundary edges and no new self-intersections;
- with a target, 95% of edited vertices within 1 mm.

All counts are **differential**: the base's own defects are not counted. The
unedited Tripo export already has thousands of self-overlapping pairs and
hundreds of creases.

Override per task with `--rules RULES.json`. For example, a repair that
deliberately sinks hidden layers sets `{"new_flips": null, "new_turned": null}`.
A `null` rule only reports, and visible back-face pixels become the binding
fold check.

## The face screen's threshold

The default WORSE/BETTER threshold, 0.0015 of DreamSim face distance, is
**provisional**. To calibrate it:
1. For consecutive gate runs of one stage (for example waves `r1w1`, `r1w2` and
   so on), screen each wave's mesh with the previous wave's evidence as the base.
2. Compare the paired deltas with the gates' own tier-1 changes.
3. Pick the smallest threshold that never calls a gate-confirmed regression
   SAME.

Until then, treat WORSE as a strong signal and SAME as "probably safe; gate to
confirm".

## Gotchas

- **Blender drops unreferenced vertices on import.** Its vertex i is the i-th
  referenced GLB row. `MeshSession` keeps that map and refuses to run if
  positions disagree. Address everything by GLB row.
- **Cycles needs an explicit depsgraph update after vertex writes.** Without it,
  Cycles keeps rendering the previous geometry while Workbench already shows the
  edit. The server does the update.
- **The back-face look paints every front face one flat grey.** Moving
  front-facing skin changes nothing there. Use the clay crop to see the shape,
  and the back-face crop only to see folds.
- **Topology defects need a patch.** A flap, fold or blob cannot be removed by
  moving vertices. `patch.py sweep` runs the same crops, back-face counts and
  face screen over patch fills: see [patches.md](patches.md).
- **Variants write only POSITION and NORMAL.** They change the moved rows and
  the normals of their one-ring, inside the base GLB's buffers. Indices, UVs,
  materials and images stay byte-identical, which `check.py` confirms.
