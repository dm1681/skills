# Shape fitting

`scripts/fit.py` moves one region of an existing textured mesh so that its renders
match the reference art, by differentiable rendering. It keeps the topology:
faces, UVs, indices, textures, skins and morph targets stay byte-identical. Only
the positions of the region's vertices change, plus the normals and tangents of
the surface they turn. Use it for geometry work the gates ask for, such as a
`LOOKALIKE` face or a shape gate short of its tolerance, when regenerating would
lose what the mesh already gets right.

The fitter never decides whether its result is better. The gate does, on the
fitted file, with `--prev` set to the base mesh's stage folder.

## Procedure

1. **Gate the base mesh**, if its stage folder does not exist yet:
   `uv run scripts/gate.py run CONFIG --stage STAGE --mesh BASE.glb --run RUN`.
   The fitter reuses that folder's renders and camera sidecars, so its shots are
   the gate's shots. Convert a mesh in another format first:
   `uv run scripts/fit.py convert BASE.fbx BASE.glb`. Conversion keeps world
   positions, so a gate run on the FBX also frames the GLB. Gate the GLB itself
   before you use it as `--prev`, because its materials come back through glTF.
2. **Choose and check the region**:
   `uv run scripts/fit.py region CONFIG --gate STAGE_DIR --mesh BASE.glb --region face --out DIR`.
   Done when the tint in `overlays/region_*.png` covers what should move and
   nothing else.
3. **Fit**:
   `uv run scripts/fit.py run CONFIG --gate STAGE_DIR --mesh BASE.glb --region face --out DIR`.
   Done when `fit.json` shows:
   - the held-out view improved or held;
   - `faces.reversed_vs_base` and `faces.folded.new` are 0;
   - every `preserved` entry is `identical`.

   The run stops by itself when `camera_check` fails.
4. **Gate the fitted mesh** with the command in `fit.json` -> `next`: the same
   config and stage, `--prev STAGE_DIR`, and a `--target-mask` for every shot the
   region shows. Done when you have read the gate's verdict, not the fitter's
   numbers.
5. **Keep or discard.** Keep the fitted mesh only if the gate improves and the
   regression check does not `FAIL`. A fit that improves only its training views
   is overfitting.

## Inputs

| Argument | Meaning |
|---|---|
| `CONFIG` | The character config. Its references are the targets. |
| `--gate STAGE_DIR` | The gate's evidence folder for this same mesh. The run stops if the mesh does not normalise as the sidecars say, or if its rasterised silhouettes miss the gate's renders. |
| `--mesh` | A GLB with one embedded buffer. Draco, meshopt and quantised geometry are refused. Other formats are converted through Blender into `--out`. |
| `--region` | `face`; `SHOT=mask.png`, a white-on-black mask over a gate render (`fullbody_front`, `head_front`, `head_q_right`...); or a vertex list (`.json` list or `{"vertices": [...]}`, `.txt`, `.npy`). |
| `--grow N` | Add N rings of vertices around the region. |
| `--falloff F` | Motion ramps from 0 at the region's edge to full strength over the outer F of its depth (default 0.25). |
| `--holdout VIEW` | The reference view kept out of the loss and reported. Default: the last head reference; `none` trains on all. |
| `--views A,B` | Restrict the views used. |
| `--w-sil`, `--w-kp`, `--w-edge` | Term weights (default 1). Data terms are balanced first, so a weight is relative say, not a unit conversion. |
| `--normals`, `--w-normal` | Add the DAViD normals term (default off, weight 0.1). |
| `--renderer` | `drtk` (default). `nvdiffrast` is for comparison only. |

Vertex lists index the GLB's POSITION accessors, joined in the order the
primitives first use them. For a single-mesh GLB that is the accessor's own
order, which is also the vertex order Blender's glTF importer creates.
`region.json` from any run is in this format, so you can edit a region and pass
it back.

The `face` region is the convex hull of the 68 face landmarks on the head-front
render (the full-body front without a head sheet), raised from the brows to the
hairline and dilated by 3%. Visible vertices inside it are selected, and the
holes that sub-pixel triangles leave are closed on the mesh graph. It takes in
hair at the temples and any circlet on the forehead. Check the overlay.

## What it optimises

- **Parameterisation.** Large Steps (Nicolet, Jacobson and Jakob, 2021). The
  region's displacement is `M^-1 u`, with `M = I + lambda L` and `L` the
  combinatorial Laplacian; AdamUniform steps `u`.
  - **Pinning.** The vertices outside the region are fixed in the solve: `L`
    keeps their edges in its diagonal, so they act as zero displacement and
    nothing outside the region can move. Masking the gradient of `u` would not
    do this, because `M^-1` couples every vertex.
  - **Lambda.** `lambda` comes from `--smooth` (a length; default 2 cm of the
    1.75 m frame) as `(smooth / median edge)^2`, because the Laplacian spreads
    a step over about `sqrt(lambda)` rings. Two stages run, coarse (`9 lambda`)
    then fine.
- **Welding.** UV and normal seams split vertices in the file. Copies with
  identical positions are welded for the solve and the rasteriser, so the surface
  is one piece and seams cannot open. The result is written back to every copy.
- **Silhouette.** DRTK rasterises at `--ss` (2) times the gate's resolution, and
  its edge-gradient estimator makes the coverage differentiable. The coverage
  is averaged down to the gate's pixels and compared with the reference matte
  from `silhouette.get_mask`.

  Head sheets are framed by the artist. Their matte is moved into the render's
  frame by the similarity that best maps the reference's head keypoints onto
  the base render's, and only a window around the face counts. Elsewhere the
  outline is hair.
- **Keypoints.** rtmlib (COCO-WholeBody) runs once on each reference and once on
  the gate's base render. Each base detection is pinned to the surface under it
  as a triangle and barycentrics. That point is projected through the camera at
  every step and pulled toward the reference's detection.
  - Full-body views use body, feet and face points; face points count half.
  - Head views use the 68 face points plus nose, eyes and ears. A similarity
    alignment, recomputed every step, removes framing.
- **Normals** (`--normals`). DAViD (Microsoft, MIT) estimates normals on each
  reference. Their axis convention is read off the reference itself: outward
  along the matte's outline, toward the viewer inside. A weak term pulls the
  region's rendered normals toward them.
- **Balance.** AdamUniform takes one step size for the whole region, set by the
  largest gradient. A keypoint pinned to three vertices therefore outshouts a
  silhouette spread over thousands, and in the arm test below the silhouette
  never moved. At the start of each stage, every data term is divided by its
  own largest per-vertex gradient in the solve's space, then weighted.
- **Stretch hinge** (`--w-edge`). Edge strain within ±15% is free. Beyond that,
  a squared hinge resists it.
- **Fold guard.** A barrier keeps every triangle the region can move above 20%
  of its base area, projected on its base normal, and keeps its fold score
  (cosine to its corners' mean normal) from going negative. Every 10 steps a
  check reverts to the last good state if:
  - a triangle turned over against the base; or
  - a triangle on sound surface newly folded: its score fell below 0 and by
    more than 0.1.

  After a revert, the barrier around the culprits is stiffened ten-fold.
  Triangles folded in the base, and their neighbours, are not sound surface:
  their scores swing with the crease. Tripo meshes carry hundreds of them; the
  raw test-character export has 420.

DreamSim and identity scores are gates, never losses. An image model driving
vertices produces fragmented, self-intersecting geometry, and the gate would
then be grading its own optimiser.

## Output

```
DIR/
  <stem>_fit.glb             positions (and turned normals/tangents) rewritten in place
  fit.json                   the log below; also printed to stdout
  region.json                the region's file vertices
  target_masks/<shot>.png    the region's footprint per gate shot, for --target-mask
  overlays/region_<shot>.png the region tinted over each gate render
  overlays/fit_<view>.png    before | after: white both, red reference only, cyan
                             render only; keypoints green (reference), red (mesh)
  overlays/displacement_*.png  displacement magnitude, inferno
```

`fit.json`:

| Key | Contents |
|---|---|
| `camera_check` | Per view: IoU of the rasterised base against the gate's render alpha. Full-body views also get the projected box against the sidecar's solved box, in px. |
| `stages` | Per stage: lambda, iterations, step size, reverts, stiffened faces, the balance scales, seconds, and every raw loss term at the first and last step. |
| `metrics` | Per view, before and after: `iou` (in the face window on head views); on full-body views, gate-style `iou_aligned` and `boundary_mean_pct_h`; keypoint error in px and in % of the view scale (all points, and points on the region); `normal_deg` with `--normals`. `held_out` marks the view outside the loss. |
| `displacement` | Largest and mean movement, in metres of the 1.75 m frame. `outside_region` must be 0. |
| `faces` | `reversed_vs_base`; `folded` (base, fitted, `new`, and `new_marginal` for edge-on wobble and base creases); degenerate triangles; the region's triangle area ratio (min, p1, p99, max). |
| `preserved` | The byte audit: bytes changed outside position, normal and tangent elements (must be 0), and hash equality of texcoords, indices, other attributes (skin weights, colours, morph targets) and images. |
| `next` | The gate command for the fitted mesh. |

## Renderers and licences

| Component | Licence | Role |
|---|---|---|
| DRTK (Meta) | MIT | Default rasteriser and edge gradients. |
| nvdiffrast (NVIDIA) | NVIDIA Source Code License: non-commercial, research or evaluation only | `--renderer nvdiffrast`, comparison only. Never ship a mesh fitted with it. |
| cholespy | BSD-3 | Sparse Cholesky solve on the GPU. |
| Large Steps / AdamUniform | Algorithm from the paper, reimplemented here | Parameterisation. |
| rtmlib with RTMPose/RTMW | Apache-2.0 | Keypoints. |
| rembg `isnet-general-use` | Apache-2.0 | Reference mattes. rembg's default model, RMBG-2.0, is CC BY-NC and is never used. |
| DAViD normal model | MIT | Optional normals. |
| PyTorch, SciPy, OpenCV | BSD / Apache-2.0 | Runtime. |

DRTK has no wheels, and its build imports torch, so it is not in the script's
inline dependencies. `fit.py setup` (or the first `run`) builds it into the
script's own uv environment with `uv pip install --no-build-isolation`, pinned
to a commit:
- **Architecture.** The build sets `TORCH_CUDA_ARCH_LIST` from the GPU. DRTK's
  default list stops at sm_90, so without it a Blackwell card gets no kernels.
- **Toolchain.** It needs the CUDA toolkit that matches torch (12.8 for the
  pinned torch 2.11) and, on Windows, Visual Studio with the C++ workload.
  torch finds Visual Studio itself, so no developer prompt is needed.
- **Time.** The first build took 4.5 minutes on the RTX 5090. A new
  environment (changed dependencies, cleared uv cache) builds it again.

`fit.py setup --renderer nvdiffrast` builds nvdiffrast v0.4.0 into the same
environment, for comparison. It took 35 seconds.

## Measured limits

Measured on 2026-10-22 on an RTX 5090 with torch 2.11 cu128. The meshes are test
fixtures only, never calibration.

| Case | Setup | Result |
|---|---|---|
| Selftest, known answer | Tripo Studio GLB, 956k triangles. Head scaled by 8/4/6% in x/y/z. Trained on full-body front, head front and head q_right; head q_left held out. | Held out: IoU 0.951 -> 0.992, keypoints 10.0 -> 1.4 px. 81% of the true displacement recovered (mean residual 0.9 of 5.0 mm). No reverts, flips or new folds. 13 s end to end. |
| Selftest, nvdiffrast | Same | 82% recovered; held out: IoU 0.992, keypoints 1.1 px. Same as DRTK within noise. |
| Face, real art | Raw Tripo export of a test character as GLB: 1.9M triangles, 14 parts. Region `face`, 19.5k vertices. Trained on full-body front, head front and 02_Head_45L; 06_Head_45R held out. | Keypoint error: held out 13.0 -> 11.7 px; head front 9.6 -> 6.6; 02_Head_45L 8.9 -> 7.0; full body 7.2 -> 6.4. Head-window IoU +0.0007. Max move 5.8 mm. No reversed or new folded triangles; UVs, indices and images byte-identical. 24 s end to end. |
| Face, gate | `gate.py` against the converted base, `--prev` | Regression PASS. Head-front tier 4: identity cosine 0.332 -> 0.404 and DreamSim 0.182 -> 0.175, both beyond noise. Held out: +0.011 / -0.009, within noise. Tier 1 DreamSim 0.1295 -> 0.1377, within noise; still LOOKALIKE. |
| Arms, real art | Same mesh. Region: a keypoint-built arms mask on `fullbody_front`. No held-out view: no second reference shows the arms. | Fitter IoU 0.903 -> 0.907. Gate `iou_aligned` 0.9114 -> 0.9148, boundary 0.461 -> 0.447 % of height: still `BORDERLINE`. The fit moved 5 mm of a 10-20 mm gap (5-10 px at 954 px tall) before crease triangles at the bracelet stopped it. |

What this means for a run:

- **Speed.** About 17 ms per iteration for three views of 1.9M triangles at
  2048 px. A 300-iteration fit optimises in 5-10 s; detection, mattes and I/O
  bring a run to about 25 s. `--normals` adds about a minute (DAViD runs on the
  CPU), plus a 430 MB model download the first time.
- **Sub-pixel triangles are fine.** At 1024 px most of a 1.9M-triangle body is
  sub-pixel. The edge-gradient estimator with 2x supersampling still converged
  (selftest full-body IoU 0.9905 -> 0.9998).
- **Depth is weakly constrained.** Recovery by axis in the selftest: 89% across
  the image, 85% vertical, 59% in depth, which only the quarter view sees. With
  front views alone, depth stays where it was, apart from smoothing.
- **Pose is not shape.** The mesh's arms are angled out further than the
  reference's. A smooth displacement field puts the needed rotation into a bend
  near the region's edge, and the fold guard stops it there. Limb angles need a
  rig or bone parameterisation, which this tool does not have.
- **Keypoints have a floor.** After the face fit, 6-11 px of keypoint residual
  remains on head views (2-3% of face size). The detector reads painted art and
  renders differently, and head-sheet views are not exactly 45 degrees. The
  same yaw mismatch shows as a silhouette offset in the q-view face window,
  which geometry should not chase.
- **Likeness trades between scales.** An earlier, unbalanced face fit improved
  head-scale identity by 0.065 but dropped tier-1 identity by 0.06, past its
  0.045 allowance: regression `FAIL`. Balancing the data terms gave the
  full-body face points equal say and brought tier 1 within noise. Always gate.
- **Normals are a check, not a driver.** DAViD normals on the test character's
  references disagree with the mesh by 18-26 degrees on average. The weak term
  moved that by under a degree, and on the held-out view it got 0.6 degrees
  worse. Leave `--normals` off unless a run needs the check.
- **Reading the gate after a face fit.** `gate.py` frames head shots from each
  mesh's own chin keypoint. A face fit that moves the chin therefore reframes
  every head shot: here the camera distance went from 1.249 to 1.276 m. The
  regression heatmaps then light up everywhere, with `hot_outside_mask_frac`
  at 0.98-0.99. Judge head shots by the likeness drops, which align faces
  themselves, until the gate reuses the `--prev` framing.

## Thresholds

The fitter sets none and reads none. Its numbers are evidence about its own
optimisation, measured on its own rasterised silhouettes. The gate's verdicts on
Cycles renders are the only pass or fail. Never steer a fit by reading a gate
threshold inside the loop. Never use a fitted mesh, or a render of one, to
calibrate anything.
