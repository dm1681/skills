# Patch contract

Vertex moves cannot remove a flap, close a fold or delete a blob: the extra
surface is still there, only hidden or bent. A **patch** deletes a declared set of
faces and rebuilds that region. The contract keeps the regression baseline safe:

- Every byte outside the patch stays identical: the original vertex buffers,
  images and materials. Each original index buffer only loses the patch's
  triangles.
- The new surface is an extra primitive with its own material and textures.
- `check.py --patch PATCH.json` verifies all of this. `patch.py fill` runs it on
  every output.

Use a patch for topology defects: flaps, shards, folds, blobs and holes. Use a
vertex-only sweep ([sweeps.md](sweeps.md)) for everything else.

## Steps

1. **Seed from evidence.** Start from what the gate saw, such as visible back
   faces in the back-face crops or a crease in clay. Done when you can name the
   region in chart coordinates. For a head that is theta (degrees) and z
   (metres), about the gate's head pivot.
2. **Select.** Write a recipe and run
   `patch.py select --base B.glb --recipe R.json --out P.json --evidence STAGE_DIR
   [--target T.npz] --preview P.png`. Read the report and the preview. Done when
   both of these hold:
   - every rim loop is free of `problems` (pinches, non-manifold edges);
   - the preview's red tint covers the defect and nothing you mean to keep.
3. **Sweep.** Run `patch.py sweep --base B.glb --patch P.json --out DIR --evidence
   STAGE_DIR --config CFG --params PARAMS.json [--target T]` with four to eight
   variants. It fills each variant, checks it, renders clay, back-face and studio
   crops through the gate's head cameras, and runs the paired face screen. Done
   when one variant passes the contract with fewer visible back-face pixels and a
   face screen of `SAME` or `BETTER`.
4. **Gate** the chosen GLB as a new run, with `--prev` set to the evidence it
   started from. `patch.py masks --base B.glb --candidate C.glb --patch P.json
   --evidence PREV_STAGE_DIR --out DIR` prints the `--target-mask` arguments. They
   cover the old and new patch faces in every gate shot, so the regression report
   shows what changed outside the patch. The regression verdict itself comes from
   face-likeness drops beyond the two runs' noise. A defect beside the eyes
   changes what the face models see, so expect it to move.

## Choosing the fill

| Mode | How | Use when |
|---|---|---|
| `chart` | A height field over a cylinder about the head pivot, or over a plane. It cannot fold. | Every rim loop projects to a simple loop. `select` reports `fillable: true`. |
| `disk` | Each rim loop is filled in 3D: minimum-area triangulation, refinement, then thin-plate fairing with the kept one-ring. Edge flips, tangential smoothing and short-edge collapses follow. | The rim crosses itself on the chart, as at flaps, slits and overhangs. |
| `auto` | `chart` when the rim allows it, else `disk`. | The default. |

| `target_mode` | The fill follows | Use it to |
|---|---|---|
| `none` | The thinnest surface across the rim | Remove a protrusion |
| `file` | `--target`: a radial grid `.npz` or a `.glb` | Rebuild toward a style-matched surface, such as a Tripo consensus forehead |
| `envelope` | The old outer surface | Remesh in place. It loses sharp creases (see Gotchas). |
| `mixed` | `--target` where the visible colour is skin (`skin_colors`), the envelope elsewhere | Resurface skin and keep hair, jewellery and reliefs |

`blend_mm` sets how fast the rim's offset from the target fades. Sweep 2-6 mm.
For `disk`, `density` 1-2 sets how many interior vertices the fill gets; above 2,
slivers appear and the check fails them.

## Recipes that worked

**Shards and flaps** (a Tripo character's temple shards: thin skin flaps fused to
a hanging hair lock):

```json
{"chart": {"type": "cylinder", "pivot": "evidence"},
 "steps": [
   {"op": "visible_back"},
   {"op": "chart_box", "boxes": [[12, 32, 1.638, 1.672], [-32, -12, 1.638, 1.672]], "mode": "keep"},
   {"op": "flood", "rings": 40, "height": {"min_mm": 0.6, "max_mm": 16}, "luma": {"min": 100}},
   {"op": "drop_small", "min_faces": 8},
   {"op": "grow", "rings": 2},
   {"op": "fix_pinches"}]}
```

Visible back faces seed the selection. The flood follows the flap while it stays
above the skin, and `luma` stops it at the dark hair. The two extra rings put the
rim on clean surface. The parameters were `{"mode": "disk", "target_mode": "file",
"density": 2, "blend_mm": 4}` with the consensus forehead target. Results:

- visible back-face pixels over the three head cameras: 3,305 → 868;
- creases around the patches: 339 → 145;
- face screen: `SAME`;
- the contract passes.

Without the `luma` stop, the flood leaks into the hair lock. Two more rings
(`grow` 4) brought the remaining visible back faces near zero. The full gate
still failed `regression` for both variants. Face tier 1 passed. Tier-4
likeness drifted past the two runs' noise:
- DreamSim got worse by 0.002-0.007 in every head view;
- identity cosine fell 0.019-0.031 in one quarter view.

The shards sat beside the eyes, and the skin they covered lies in the hair
lock's shadow. Removing a defect next to the face can cost measured likeness
even when the geometry is right: take that trade to the user.

**Smooth skin** (chart fill): `chart_box` around the area, then `height`
(rel `target`, ±5 mm), then `fix_pinches`. On real skin this gave a minimum
angle of 4-6 degrees, every face facing out, and no new creases.

## Reading the select report

- `fillable`: `true` when every rim loop is simple on the chart and nested the
  right way. `chart` mode needs it; `disk` mode does not.
- `loops[].crossings_at`: where a rim crosses itself, as `[theta, z]` points.
  The preview circles them. A crossing means the rim runs over two layers at
  once: under an overhang, along a fold, or across a flap's two sides.
- `problems`: pinches (a rim vertex with two ways out) and edges with more than
  one kept or patch face. `fix_pinches` absorbs the kept faces at pinches.
- `components`: patch pieces. Each piece is filled independently.

## Gotchas

- **Overhangs fold the chart.** Where a hair roll's S-curve turns edge-on to the
  head axis, its projection folds over. Any rim that crosses there crosses
  itself. Keep chart rims on outward-facing, single-layer surface, or use
  `disk`. The `layers` op finds the multi-layer columns, but on a mesh whose
  hair overhangs along long curves it spreads far along them.
- **`thin` and `covered` flag more than flaps.** They also flag the outer skin
  that lies on a hidden fold, and skin just under a tight overhang. Combine them
  with a region and a height window.
- **Hidden folds under the visible skin** (several surfaces stacked within a
  millimetre) are not solved yet. Disk-filling the covered layers' slits made
  strips that face inward. Repair those with vertex moves (compress the layers)
  until a fold-collapse fill exists.
- **`envelope` resamples.** A sharp crease (a brow line, a fold edge) aliases
  into streaks at the new vertex spacing. Use it on smooth regions.
- **Liepa's dihedral criterion** (`liepa_dihedral: true`) aligns the first
  triangulation with the kept faces around the rim. When those are crumpled, it
  copies the crumple: in the test it left more than twice the visible back faces
  of the minimum-area start. It is off by default.
- **Texture under an overhang.** `transfer` casts rays from `ray_out_mm` above
  the new surface. Under a hair lock, rays from 8 mm out can hit the lock and
  paint hair colour onto the new skin. Sweep `ray_out_mm` 2-8 and look at the
  studio crops.
- **Rim normals.** Rim rows keep the kept side's stored normals, so shading has
  no seam. Those normals were computed with the deleted faces, so `blend` eases
  the interior into them over `normal_feather_mm`.
- **Downstream assets.** Each patch adds one primitive with one material and PNG
  textures, and drops the normal map in the patch. Engines import it as an extra
  material slot. Stacked patches add one primitive each.
- **The face screen threshold is provisional** (see [sweeps.md](sweeps.md)).
  Across the shard sweeps, variants with nearly the same geometry scored paired
  deltas from +0.0014 to +0.0037. Treat `WORSE` close to the threshold as
  "gate it".

## Stitching a part

`patch.py stitch` replaces the region of the character that a separately made
part covers. The part might be a torso or arm generated on its own at full
resolution. Use it when a part, not the whole character, is the unit of
generation.

1. **Register** the part into the character's glTF space, so the same rig frame
   applies to both.
2. **Declare the seams** as planes in the rig frame:
   `{"planes": [{"point": [x, y, z], "normal": [nx, ny, nz], "radius": r}]}`. Each
   normal points into the part's kept side.
   - A plane without a radius cuts everywhere it extends. With a radius, it cuts
     only within r of its axis, like a disk.
   - A torso needs neck and waist planes plus shoulder planes with radii. Without
     the radii, a shoulder plane nearly level with a hanging arm would also slice
     through the chest.
   - An arm needs one plane.
3. **Run**
   `patch.py stitch --base CHAR.glb --part PART.glb --seams SEAMS.json --out OUT.glb
   [--params P.json]`. It works as follows:
   - It cuts the part exactly along the planes, half the gap (`gap_mm`, default
     8) inside them.
   - It deletes the character's faces within `reach_mm` of the part, out to half
     the gap past the planes. It never deletes faces matched by `protect`:
     `{"luma_max": L}`, `{"colors": [...], "tol": 40}`, or `{"above_part_mm": d}`
     (more than d above the part's surface along its outward normal). Use it for
     hair lying on the body the part covers. Prefer `above_part_mm` when the
     outfit shares the hair's colour. It then removes the staircase teeth from that
     rim.
   - It pairs each character rim with the part rim it meets and bridges them with
     a band. The band is zipped by turn around the loop, refined, faired with
     both sides' one-rings, and cleaned (no chords along a rim).
   - The band's texture blends the two sides' colours across it.
   - The output keeps the character's bytes outside the replaced region identical
     and adds the part, with its own material, and the bands as primitives.
     `check.py --patch OUT.glb.patch.json` verifies it.

A real forearm, cut out of a character and stitched back in, came out closed with
no new creases or slivers in 12 s. Put seams through smooth skin or under
jewellery: a band smooths any relief inside its gap, and on a bracer edge that
shows as a softened ridge.

## Self-test

`uv run scripts/selftest_patch.py` builds a textured sphere with a spike, patches
it in both modes, stitches a second sphere's front onto a plain one, and asserts
the contract each time (about 15 s).
