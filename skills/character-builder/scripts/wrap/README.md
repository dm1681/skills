# Base-mesh wrap: the GLB stage

`wrap.py` deforms a Character Creator base mesh onto a generated character mesh
(the target, e.g. a Tripo model) and projects the target's colours onto the base's
skin textures. The base keeps its clean topology, rig, face blendshapes, eyes, teeth
and lashes. The likeness comes from the target. The target's hair, outfit, trim and
accessories are layered on top as one extra primitive.

This stage needs no Character Creator GUI. It ends with the posed wrap, its skin
textures and the iris colour, all of which the Character Creator round trip reads
(see [Hand-off](#hand-off-to-the-character-creator-round-trip)).

## Requirements

- `uv`. Every script declares its dependencies inline. If `uv run` fails with
  "untrusted mount point" or "trampoline failed", point `UV_PYTHON` at a Python
  3.10+ that uv did not install.
- Blender (headless) for the head renders. It is found the way the
  character-measurement skill's `bclient.py` finds it: `--blender`, `$BLENDER`, then
  the usual install folders.
- The character-measurement skill as a sibling of this skill. `meshkit`,
  `patchkit`, `bclient` and `blender_server` are imported from its `scripts/`
  folder. Set `CM_SCRIPTS` if it lives somewhere else.
- MediaPipe runs in its own environment (`lmk_detect.py`). On first use the face
  landmarker model downloads to `~/.cache/character-measurement/mediapipe/`, or is
  taken from `$FACE_LANDMARKER_TASK`.

## Quick start

```bash
uv run wrap.py init WS --target TARGET.glb --target-front=+X \
    --base BASE_POSED.glb --base-front=-Y \
    --reference FULL_BODY.png HEAD_FRONT.png [--hair-mask HAIR.npy] \
    [--set chest_stiff=4 presmooth=40 fair_region=chest]
uv run wrap.py run WS                    # about 3 minutes
uv run wrap.py preview WS                # close-up renders: WS/previews/sheet.png
```

Write the front axes with `=`. Argparse would read a bare `-Y` as an option.

- The base is the posed base GLB (the base character exported in the target's
  stance), e.g. a USD export converted to GLB.
- Tripo API models face `+X`. Most other GLBs face `-Y`.
- Give the references as full-body art plus a head close-up when you have one. The
  iris colour is taken from the picture with the largest eyes.

## Steps

`run` chains the steps below. Each step can also run alone (`wrap.py STEP WS`)
after a parameter change, and records its inputs, measured values and outputs in
`WS/wrap.json`.

| Step | What it does | Main outputs |
|---|---|---|
| `label` | Renders three head views of the target and runs MediaPipe on them. Labels every target face as skin, hair, feature (eyes, brows, lips, nostrils), trim, outfit, accessory or paint. | `labels.npy`, `face_flags.npz`, `previews/labels.png` |
| `align` | Similarity ICP of the base skin onto the target skin. Measures the topology regions on the base. | `align.npz`, `regions.npz` |
| `fit0` | Non-rigid wrap without landmarks. | `fit0.npz`, `previews/fit0_overlay.png` |
| `landmarks` | Renders the first wrap with the same physical cameras and pairs its landmarks with the target's. Eye contours snap to the lid ring. | `marks.npz` |
| `fit` | Non-rigid wrap with the landmark pairs. | `fit.npz`, `previews/fit_overlay.png` |
| `fair` | Optional: re-solves sharp creases in the chest band (bra-cup rims) as a smooth bi-Laplacian surface. | `wrap.npz` |
| `write` | Writes the naked GLB in the target's glTF world and the round-trip files. Each eye takes its socket's affine map, clamped. Teeth and tongue take the mouth's similarity. Lashes follow the displacement field. Clothes, hair cards, beards and brows of the base are dropped. | `out/naked_geometry.glb`, `handoff/` (incl. `wrapped_posed.glb`, base GLB world) |
| `bake` | Projects the target's colours onto the skin tiles: fills, de-lighting, paint and shadow removal, seam levelling, iris tint. | `out/naked.glb`, `textures/*.png`, masks and previews |
| `composite` | Adds the target's hair, outfit, trim and proud accessories as one primitive, for the gate. `--onto GLB --out OUT` dresses another model in the base GLB's world instead (the finished character). | `out/dressed.glb` |

### Topology regions (no metre boxes)

Every region is measured on the base itself, so it holds for any Character Creator
base and body type:

- **Eyes.** The eyeball centre and radius come from the `Std_Eye_*` meshes. The lid
  ring and eye pocket are the skin within a few eyeball radii. The lids fold into
  closed pockets, so there is no hole to fit.
- **Mouth.** The centre is the lip line: the most recessed point of the midline
  profile in front of the upper incisal edge. Its size comes from the upper teeth's
  width.
- **Hands and feet.** Nails tell fingers from toes. Each limb is cut along its
  forearm or shin axis at the narrowest section before the palm or heel flares (the
  wrist, the ankle). Option: stiffen the feet only near the toes (`foot_region`).
- **Chest band.** It runs from the neck front (head|body tile border) to below the
  armpits (arm|body border) and is as wide as the armpits, front half only.
- **Small skin pieces.** These are bits inside the eye pockets with no data. They
  follow the nearest main surface, which keeps the solve from going singular.

### Texture fixes (bake)

- **Fill instead of a CC5 skin gain.** Texels under hair, removed garments or
  removed paint are filled from the neighbouring projected skin. The fill is a
  harmonic fill over the welded skin graph, so UV seams and UDIM borders are one
  surface. Projected and filled skin meet across a feathered mask.
- **Fine texture across the fill.** The projected skin's fine texture (pores, body
  hair) continues into the fill, mirrored and fading. The base texture's grain is
  added on top, with the base's own painted features suppressed.
- **Exclusions.** Hair, outfit, trim, accessory and paint labels are excluded, each
  grown by `exclude_grow_mm`. Inside the face oval, texels much darker than the
  local skin and outside the eye, brow, lip and nostril zones are removed: tear
  streaks and smudges.
- **Shadow and bleeding.** Next to hair and cloth, broad darkening (blurred
  luminance) is removed as cast shadow, and colour bleeding as trim or cloth ghost.
  Fine strokes such as body hair stay.
- **De-lighting.** One gain per wrapped vertex undoes the target's baked shading:
  log luminance is regressed on ambient occlusion (against the target, hair ignored)
  and the normal, fitted on clean body skin. Face features keep their own shading.
- **Seam levelling.** Colours on both sides of every welded UV seam and UDIM tile
  border move to their mean, in two passes. Per seam vertex first (the correction
  decays into each island over 4 cm). Then per texel along every seam edge
  (`seam_band_px`): about one sample per texel of edge length, the colour 1, 2.5 and 4
  texels inside each side (as clean.py measures a seam), each side taking half the
  step, fully up to 4 texels in and fading out over 24. The vertex pass alone left
  steps that vary along an edge or hug it, such as a projected hair stroke or streak
  running along the inner-leg seam: a test character's naked wrap failed clean.py's seam rule with
  68 mm (51 mm above delta-E 10); after the texel pass 0 mm, and 23 mm above delta-E 5
  on the level-2 FBX (was 144 mm).
- **Graft of the base's own skin** (`graft_parts`). Some parts of a projection fail
  close up however clean the bake is: the base's hands and feet are rigid parts whose
  fingers and toes never line up with the target's painted gaps and wrist creases, the
  target paints smoky lids and nostril shading, and the projection never reaches the
  armpits or the finger and toe webs. Just before seam levelling, those parts take the
  untouched base's diffuse instead (`graft_textures`, else the base GLB's own), with
  its gutters padded first, its fine painted detail softened to `graft_detail`, and
  per part a colour gain in linear light that matches the band round the part, blended
  over a smooth weight measured on the base's topology. Brow paint above the eyes
  stays. On a bodybuilder it removed painted finger and toe gaps, a lid band, a
  nostril spot and an armpit seam; `legs_back` replaced a dot lattice the generator
  had painted on one calf. The seam levelling then matches the graft's borders like
  any other colour.
- **Seams of the subdivided deliverable** (`seam_subd_glb`). The texel seam pass
  above works on the level-0 cage. The level-2 FBX's UV seams curve a few texels away
  from the cage's straight edges at the finger webs and inner eye corners, so a step
  levelled beside the cage edge can sit on the subdivided seam, where clean.py
  samples. With `seam_subd_glb` set, the texel pass runs again on that GLB's UV
  layout. On the bodybuilder this took the seam FAILs at the finger webs and inner
  eye corners to 0 mm over the line.
- **Iris.** The iris colour is sampled inside MediaPipe's iris circle on the
  reference art, falling back to the target's painted iris. It tints the base's
  iris textures and is written to `wrap.json` (`derived.iris`) and
  `handoff/handoff.json`.

## Adapting to a new character

Most characters need only these. Judge each change on the listed picture, then
re-run from the named step.

| Parameter | When | Judge on | Re-run from |
|---|---|---|---|
| `--target-front`, `--base-front` | Always check: Tripo `+X`, glTF default `-Y` | `previews/fit0_overlay.png` (green base over magenta target) | `init` |
| `--hair-mask` | When the colour heuristic mislabels hair (similar hair and skin colours, very long hair) | `previews/labels.png` (hair = dark blue) | `label` |
| `skin_seed_z` | When the target has no bare skin on the shins (boots, trousers): give a band that is bare skin | `labels.png` (skin = tan) | `label` |
| `outfit_z`, `outfit_min_cm2` | Garments outside hips to chest (sleeves, trousers) | `labels.png` (outfit = light blue, accessory = green) | `label` |
| `eye_zone`, `feature_grow`, `lip_grow` | Heavy lash wings or bushy brows lose their paint; moustaches leak onto the lips | `labels.png` (feature = red, paint = orange) and `previews/mask_Std_Skin_Head.png` | `label` |
| `chest_stiff`, `presmooth`, `fair_region=chest` | Bras: the cups and gore shape the chest; very large bust morphs leave folds. A bikini elf used 4 / 40 / chest | `previews/sheet.png` torso; `fit_overlay.png` | `fit0` |
| `foot_region` | The target has raised heels or shoes: `90` stiffens only the toes | Feet in `sheet.png` and the gate silhouette | `align` |
| `face_paint` | `remove` (default) drops painted streaks in the face. Use `keep` when the art has face markings that should stay | `sheet.png` head views; tier-1 face score | `bake` |
| `graft_parts` | Add `legs_back` when the generator invented detail on the backs of the legs (the art shows only the front); drop a part whose projected colour is right and the base's skin is not (a painted design, a scar) | `previews/mask_*.png`, the clean check's texture crops | `bake` |
| `seam_subd_glb` | Set for the clean-base route: the untouched base's level-2 `_rest.glb` (see `../cc5/README.md`) | clean.py `uv_seams` on the FBX | `bake` |
| `iris` | Override the sampled colour: `[r, g, b]` sRGB | Head views | `bake` |
| `dark_drop`, `dark_reach_mm`, `paint_chroma` | Real shading or colour being removed (too low or too wide), or ghosts left (too high) | `mask_*.png`: magenta = removed paint or shadow, blue = covered, orange = nothing hit, green = projected | `bake` |

How to read the pictures:

- **`labels.png`.** Front and back splats of the target labels. Ears, fingertips
  and lips must be skin. Brows, eyes and lips must be features. Hair must reach the
  scalp.
- **`fit*_overlay.png`.** Front and side splats. Green (the wrap) should hide the
  magenta skin everywhere except under hair (grey).
- **`mask_*.png`.** Per-tile texel states. Large magenta areas on plain body skin
  mean the dark test is too aggressive.
- **`tex_*.jpg`.** The baked tiles at 1024 px.
- **`sheet.png`** (`wrap.py preview`). Head front and quarter, torso, hips front and
  back, naked over dressed. Pass `--glb LABEL=GLB` (several allowed) to compare
  against another wrap of the same target from identical cameras.
- **The gate.** Measure the composite with character-measurement:
  `gate.py run CONFIG --stage generated --mesh WS/out/dressed.glb` (add
  `--front-axis=+X` for a `+X` target).

## Workspace

```
WS/wrap.json            inputs, parameter overrides, derived values, outputs, run log
WS/labels.npy           per target face: 0 skin 1 hair 2 feature 3 trim 4 outfit 5 accessory 6 paint
WS/face_flags.npz       in_oval, in_feature, in_lips per target face; target iris centres
WS/lmk/                 head renders, cameras, MediaPipe landmarks (target and wrap)
WS/align.npz            Tm (base rig -> target rig), aligned welded skin
WS/regions.npz          topology regions per welded base vertex
WS/fit0.npz fit.npz wrap.npz   V (wrap), X0 (aligned rest), F, row2s, fsel
WS/marks.npz            landmark pairs
WS/out/                 naked_geometry.glb, naked.glb (textured), dressed.glb
WS/textures/            <Material>_Diffuse.png per skin tile and eye
WS/handoff/             files for the round trip (below)
WS/previews/            labels, overlays, masks, tile previews, render sheets
```

## Hand-off to the Character Creator round trip

`WS/handoff/handoff.json` lists everything. In detail:

- **`handoff/wrapped_posed.glb`** is the naked wrap in the base GLB's own world and
  units (the `align` similarity undone), row for row like the base GLB minus the dropped
  meshes. It is the `--wrapped` input of `../cc5/make_target.py`, with the base GLB as
  `--posed`.
- **`handoff/wrap.npz`** is the posed wrap of the welded base skin, in the target's
  rig frame:
  - `V`: the wrapped positions.
  - `X0`: the aligned rest positions.
  - `F`: the welded faces.
  - `row2s`: base GLB row to welded vertex (`-1` = not skin).
  - `fsel`: the base's skin faces.

  The displacement `V - X0` is what becomes the morph.
- **`handoff/marks.npz`** holds the landmark pairs plus the eye centres and radii
  (`eye_c`, `eye_r`), the eye pocket (`pocket`), the lid rings (`ring_R`, `ring_L`),
  the mouth centre (`mouth_c`) and the target's painted iris centres
  (`target_eyes`, alias `tripo_eyes`).
- **`handoff/base_to_target_rig.npy`** is the 4x4 similarity from the base's rig
  frame to the target's. A rig frame is `meshkit.Frame(GLB positions, front axis)`:
  facing -Y, 1.75 m tall, feet on z = 0.
- **`textures/Std_Skin_{Head,Body,Arm,Leg}_Diffuse.png`** (4096 px, lossless) are
  the skin tiles. `Std_Eye_*` and `Std_Cornea_*` are the tinted irises. Load them
  as Diffuse on the matching materials.
- **The iris colour** (sRGB) is in `handoff.json` (`iris_srgb`) and in `wrap.json`
  (`derived.iris`), with the picture it came from.
- **`out/naked.glb`** is the textured naked wrap in the target's glTF world, posed
  like the base GLB. Use it for checks.

After the round trip, `wrap.py composite WS --onto FINAL_POSED.glb --out DRESSED.glb`
puts the same hair, outfit and accessories on the finished character (a posed export in
the base GLB's world, e.g. `usd_to_glb.py` output of CC5's posed USD), so the gate
compares it with the art like `out/dressed.glb`. The cloth clearance is skipped there.
CC5 places its export about a centimetre off the wrap's world (10 mm behind and 2-5 mm
below on a test character), so the dressing first moves by the translation that fits the wrap's
head skin onto the model's (`onto_align`, recorded with its residual in `wrap.json`):
unaligned, brows sank into the forehead and tier-1 DreamSim read 0.142 instead of 0.132.

## Limits

- **Fills are smooth colour.** A fill under a garment or hair has the neighbouring
  skin's colour and some carried texture, nothing more. Skin details the target
  never showed come back flat, such as nipples under a bra. The scalp under hair is
  skin-coloured: a hair-coloured scalp is a round-trip choice.
- **Face paint and likeness.** If the reference art itself has face markings,
  `face_paint=remove` costs face likeness. Removing the base's own painted forehead
  ornament does too.
- **Composite only.** In the composite, skin is pushed under the outfit
  (`cloth_clearance_mm`). Deep cloth creases, such as a groin fold, can still show
  slivers of skin. The naked base is not affected.
- **Fused geometry.** The target's fused fingers and toes are not fitted (stiff
  hands and feet). Beards and hair come from the target as fused shells.
- **Faces under beards.** Landmarks covered by a beard are unreliable, so many pairs
  are dropped as outliers. The jaw under a beard keeps the base's shape.
- **Heuristic labels.** The labels assume bare shins, a garment band from hips to
  chest, and a face found by MediaPipe on a front head render. Check
  `labels.png` for every new character.

## All parameters

Set them with `wrap.py set WS NAME=JSON ...` (or `init --set`). `wrap.py show WS`
prints the current values. Distances are rig-frame metres or millimetres on a
1.75 m character.

**label**

| Parameter | Default | Meaning |
|---|---|---|
| `skin_seed_z` | `[0.12, 0.42]` | Rig z band(s) [lo, hi] (m) where the target shows bare skin; the skin colour model is learnt there. A list of bands is allowed. |
| `skin_chroma_tol` | `[0.045, 0.12]` | Chromaticity distance (linear rgb / sum) from the skin median: below the first value clear skin, above the second never skin; between, skin unless dark (blush, lips, ears). |
| `skin_warm_tol` | `0.2` | Chroma limit for warmer-than-skin variants (redder, not bluer: ear tips, fingertips, lips). |
| `skin_dark_ratio` | `0.35` | Faces darker than this luminance ratio (to the skin median) and off the clear-skin chroma are not skin. |
| `skin_black_ratio` | `0.1` | Faces darker than this luminance ratio are never skin. |
| `skin_island_cm2` | `3.0` | Skin patches smaller than this inside non-skin (highlights on cloth or hair) join their surroundings. |
| `trim_hue` | `[20.0, 70.0]` | Hue range (deg) of metallic trim (gold) among non-skin faces. |
| `trim_sat` | `0.25` | Min saturation of trim. |
| `trim_val` | `0.35` | Min value (brightness) of trim. |
| `trim_min_ratio` | `0.5` | Min luminance ratio (to the skin median) of trim: dark warm strokes (body hair) are not metal. |
| `min_component_cm2` | `1.5` | Non-skin patches smaller than this stay skin (nipples, moles, navel shading). |
| `hair_cap_mm` | `45.0` | Without a hair mask: non-skin patches reaching this close to the top of the model are hair. |
| `hair_min_cm2` | `25.0` | Without a hair mask: other non-skin patches above the neck and outside the face features, larger than this, are hair (beards). |
| `outfit_z` | `[0.75, 1.48]` | Rig z range (m) of a garment patch's centroid; larger non-skin patches there are the outfit. |
| `outfit_min_cm2` | `20.0` | Min area of a garment patch; smaller non-skin patches are accessories. |
| `feature_grow` | `1.7` | Growth of the brow polygons about their centres (face features keep their paint; bushy brows need more). |
| `eye_zone` | `[1.8, 3.0, 1.3]` | Eye feature zone: the eye contour grown along the eye (lash wings), upward (lashes, lid paint) and downward. Paint outside it in the face oval (tear streaks) is removed. |
| `lip_grow` | `1.08` | Growth of the outer lip polygon (small: moustaches sit right above it). |
| `oval_shrink` | `0.97` | Shrink of the face oval: target faces inside it are never hair. |
| `head_cam` | `"auto"` | Head camera for landmark renders: 'auto' or {"z": m, "pivot": [x, y], "distance": m}. |

**align**

| Parameter | Default | Meaning |
|---|---|---|
| `chest_above` | `0.07` | Chest band top: neck-front height plus this fraction of the torso (neck front to crotch). |
| `chest_below` | `0.33` | Chest band bottom: armpit height minus this fraction of the torso. |
| `chest_x` | `1.35` | Chest band half-width as a multiple of the armpit's |x|. |
| `limb_axis_mm` | `[300.0, 450.0]` | Distance window from the nail tips where the forearm/shin axis is measured (must lie above the wrist/ankle). |
| `foot_region` | `"ankle"` | Stiff foot region: 'ankle' (everything below the ankle) or a distance in mm from the toenails (stiff toes only, so a target with raised heels still shapes the heel). |
| `limb_flare` | `1.35` | Walking from forearm/shin to the tips, the wrist/ankle is the narrowest slice before the radius grows past this factor of it (palm, heel). |
| `ring_r` | `0.16` | Lid-margin ring: skin within (1 + this) eyeball radii of the eye centre, in front. |
| `pocket_r` | `0.35` | Eye pocket: skin within (1 + this) eyeball radii (no data pull). |
| `icp_thresholds_mm` | `[60.0, 30.0, 15.0]` | Similarity-ICP correspondence distances, coarse to fine. |
| `icp_samples` | `[200000, 400000]` | Surface samples on the base skin and the target skin. |

**fit**

| Parameter | Default | Meaning |
|---|---|---|
| `stages` | `[[150, 80, 4], [90, 50, 4], [55, 30, 4], [35, 20, 4], [22, 12, 5], [15, 8, 5]]` | [smoothness length mm, reach mm, iterations] per stage; stiffness alpha = length^4. |
| `data_labels` | `["skin", "feature", "paint", "outfit", "accessory"]` | Target labels the skin is fitted to. |
| `cloth_labels` | `["outfit", "accessory"]` | Data labels the skin sits under (moved inward by outfit_offset_mm, weighted by outfit_weight). |
| `outfit_offset_mm` | `2.5` | Garment targets are moved this far inward (skin sits under the cloth). |
| `outfit_weight` | `0.6` | Data weight of garment targets. |
| `attract_samples` | `120000` | Target samples pulling the base into ears, fingers, folds. |
| `normal_agree` | `0.4` | Min normal agreement (cos) for a correspondence. |
| `limb_stiff` | `6.0` | Stiffness multiplier beyond the wrists and ankles (generated fingers are fused). |
| `limb_data` | `0.25` | Data weight beyond the wrists and ankles. |
| `limb_blend_mm` | `20.0` | Ramp of the hand/foot stiffness above the wrist/ankle cut. |
| `chest_stiff` | `1.0` | Stiffness multiplier in the chest band (raise it when a bra's cups and gore should not shape the chest). |
| `presmooth` | `0` | Taubin rounds smoothing the base's chest before the fit (removes folds a big-bust morph leaves); 0 = off. |
| `eye_stiff` | `[25.0, 6.0]` | Stiffness of the eye block: inner, outer. |
| `eye_stiff_r` | `[1.76, 2.47]` | Eye block radii (eyeball radii): inner, outer. |
| `eye_nodata_r` | `[1.41, 2.12]` | No data pull inside the first radius, weak (eye_data_weak) inside the second (eyeball radii). |
| `eye_data_weak` | `0.3` | Data weight in the weak eye ring. |
| `mouth_stiff` | `8.0` | Stiffness of the mouth block. |
| `mouth_stiff_r` | `0.75` | Mouth block radius (upper-teeth half-widths). |
| `mouth_nodata_r` | `0.61` | Weak data (mouth_data) inside this radius (upper-teeth half-widths). |
| `mouth_data` | `0.5` | Data weight inside the mouth's weak radius. |
| `face_blocks` | `"with_marks"` | When the eye and mouth blocks (and the eye-pocket data cut) apply: 'always', or 'with_marks' (only in the fit that uses landmarks). |
| `mark_weight` | `0.0004` | Weight of each landmark pair (about a few cm^2 of surface). |
| `iris_keepout_mm` | `12.0` | No attract samples this close to the target's painted iris centres. |
| `outside_pull` | `true` | Pull skin that ends up outside the target volume back onto its skin. |

**landmarks**

| Parameter | Default | Meaning |
|---|---|---|
| `lmk_views` | `[0, -25, 25]` | Head view azimuths (deg) for landmark detection. |
| `lmk_res` | `1024` | Landmark render resolution (px). |
| `lmk_distance` | `0.9` | Head camera distance (m, rig frame). |
| `lmk_samples` | `48` | Cycles samples for landmark renders. |
| `lmk_outlier_mm` | `25.0` | Landmark pairs farther apart than this after the first fit are dropped. |
| `eye_shrink` | `0.88` | Eye-contour targets move this fraction of the way from the painted iris centre (painted liner sits outside the lid margin). |

**fair**

| Parameter | Default | Meaning |
|---|---|---|
| `fair_region` | `"none"` | 'chest' to fair sharp creases in the chest band (bra-cup rims), or 'none'. |
| `fair_deg` | `35.0` | Dihedral angle (deg) that seeds a crease. |
| `fair_rings` | `2` | Vertex rings around the seeds that are re-solved. |

**write**

| Parameter | Default | Meaning |
|---|---|---|
| `keep` | `"^Lash"` | Regex of extra base meshes kept in the naked output (CC_Base_* are always kept). |
| `eye_stretch` | `[0.85, 1.15]` | Clamp of the eyeball's socket-affine stretches around their median (a squeezed socket otherwise stretches the eye). |
| `teeth_ball` | `1.7` | Teeth and tongue follow the similarity of the skin within this many upper-teeth half-widths. |

**bake**

| Parameter | Default | Meaning |
|---|---|---|
| `tex_size` | `4096` | Skin texture size per UDIM tile (px). |
| `ray_out_mm` | `10.0` | Projection rays start this far outside the wrapped skin. |
| `ray_reach_mm` | `12.0` | Accept target hits within this distance of the wrapped skin. |
| `project_under` | `false` | Where hair or cloth hovers above the skin (first hit more than under_lift_mm outside it), project the target skin found beneath instead of filling. |
| `under_lift_mm` | `3.0` | Height above the wrapped skin from which a covering hit counts as hovering. |
| `exclude_grow_mm` | `{"hair": 4.0, "outfit": 4.0, "accessory": 4.0, "trim": 8.0, "paint": 2.0}` | Exclusion grows this far around each non-skin label (strap edges, trim ghosts). |
| `feather_px` | `24.0` | Feather between projected skin and filled skin (px at tex_size). |
| `delight` | `1.0` | Strength of the de-lighting (0 = off, 1 = remove the fitted AO/normal shading). |
| `delight_clamp` | `[0.75, 1.45]` | Range of the de-lighting gain. |
| `delight_features_keep` | `1.0` | How much face features (eyes, brows, lips, nostrils) are spared from de-lighting (1 = untouched: their darkness is the feature). |
| `ao_rays` | `48` | Rays per vertex for ambient occlusion. |
| `ao_ignore` | `["hair"]` | Target labels that do not occlude for the de-lighting AO (hair framing a face would brighten it; hairline shadow is handled as paint). |
| `face_paint` | `"remove"` | 'remove' paint inside the face oval outside the features (tear streaks, smudges), or 'keep' it. |
| `ao_reach_mm` | `250.0` | Ambient-occlusion ray length. |
| `dark_drop` | `0.22` | Texels this fraction darker than the local skin are paint or cast shadow, inside the face oval (outside features) and near hair or garments. |
| `shadow_blur_px` | `10.0` | Blur (px at tex_size) of the luminance and chroma judged next to hair and cloth (broad shadow and bleeding, not fine strokes such as body hair). |
| `paint_grow_px` | `12` | Margin (px at tex_size) dropped around paint and shadow texels (their paler fringes). |
| `paint_chroma` | `0.05` | Near hair and garments, texels this far (chromaticity) from the local skin are colour bleeding (trim, hair) and are refilled. |
| `dark_reach_mm` | `35.0` | How far from hair and garments dark texels count as cast shadow or ghosting. |
| `local_mm` | `45.0` | Radius of the local skin reference (surface neighbourhood). |
| `fill_extend_px` | `96.0` | The projected skin's fine texture (pores, body hair) continues this far (px at tex_size) into filled areas, mirrored and fading, so a fill does not end in a hard line. |
| `fill_detail` | `1.0` | Skin grain (base texture high-pass) added in filled areas. |
| `detail_gain` | `0.35` | Skin grain added in projected areas (keeps filled and projected skin alike). |
| `detail_sigma_px` | `3.0` | Grain high-pass radius (px at tex_size). |
| `detail_clip` | `0.06` | Grain amplitude limit (log luminance). |
| `seam_level` | `true` | Match colour across UV seams and UDIM tile borders. |
| `seam_band_px` | `24.0` | Texel-level seam match: along every welded UV seam and tile border, the colour step measured 1-4 texels inside each side is split between the sides at every texel of the edge, fully up to 4 texels in and fading out over this many (px at tex_size); 0 = vertex-level levelling only. |
| `seam_subd_glb` | `null` | GLB of the untouched base at the deliverable's subdivision level (the `_rest.glb` that clean.py writes for the untouched base's level-2 export): the texel seam match runs again on its UV seams, which curve away from the cage's at finger webs and inner eye corners. Subdivided UVs depend on topology only, so one export serves every character on that base. None = off. |
| `seam_subd_band_px` | `24.0` | seam_band_px of the subdivided seam pass. |
| `seam_subd_rounds` | `3` | Rounds of the subdivided seam pass. |
| `graft_parts` | `["hands", "feet", "eyes", "nose", "temples", "unseen"]` | Parts that take the base's own skin, tone-matched, instead of the projection (before the seam pass): hands, feet (rigid base parts: painted finger and toe gaps never line up), eyes (lids and sockets; brow paint stays), nose (lower nose, nostrils), temples (side of the head, ears), unseen (skin the projection missed below the head: armpits, finger and toe webs), legs_back (backs of the legs, for invented detail there). [] = off. |
| `graft_textures` | `null` | Folder with the untouched base's <tile>_Diffuse.png; None = the base GLB's own base-colour textures. |
| `graft_detail` | `0.25` | Share of the base texture's fine detail kept in the graft (its painted knuckle and lid creases have no geometry under them). |
| `graft_detail_sigma_px` | `12.0` | Radius (px at 4096) separating the graft's fine detail from its colour. |
| `graft_brow_dark` | `0.35` | eyes: texels darker than this share of the skin round the eye, above it, are brow paint and keep the projection. |
| `graft_unseen_rounds` | `6` | unseen: neighbour-averaging rounds of the missed share (so both sides of a UV seam take the same weight). |
| `graft_legs_back_deg` | `[100.0, 135.0]` | legs_back: full graft within the first angle from straight back, none beyond the second (deg). |
| `iris` | `"auto"` | Iris colour: 'auto' (reference art, else the target's painted iris) or [r, g, b] sRGB. |
| `jpeg_quality` | `95` | JPEG quality of the textures embedded in the GLB (PNG copies are written for the round trip). |

**composite**

| Parameter | Default | Meaning |
|---|---|---|
| `dress_labels` | `["hair", "outfit", "trim", "accessory"]` | Target labels layered on top of the wrap. |
| `cloth_clearance_mm` | `1.5` | In the dressed composite only, skin poking through the outfit or less than this under it is pushed inward (the naked base keeps the fitted shape); 0 = off. |
| `onto_align` | `"head"` | composite --onto: 'head' moves the dressing by the translation that fits the wrap's head skin onto the other model's (a CC5 export sits a centimetre or two off the wrap's world, and hair or a beard placed for the wrap then floats or sinks); 'none' places it as is. |
| `dress_min_cm2` | `1.0` | Accessory and paint patches smaller than this never join the dressing. |
| `proud_mm` | `1.5` | Accessory and paint patches join the dressing only when they stand this much higher off the wrapped skin than the target skin around them (gems, chains). |