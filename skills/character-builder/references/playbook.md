# Playbook

What has worked when building characters from reference art, and what has not.
Decide by situation: the deliverable, the art, the gap the checks and the sheet
show.

## Principles

- **Clean at close range is not optional.** A character the user looks at up
  close all day must hold up at inspection distance. Likeness never excuses holes,
  faceting, seams, painted-on shading, smears or dead eyes.
- **The generator sets the likeness ceiling.** Spend effort on the input and the
  generator settings before any edit loop. In past builds, a day of edit loops
  moved a face score by about its own noise, while a better generation (finer
  geometry, or a head made from real head views) moved it ten times further.
- **Image-to-3D output is never clean by construction.** It is a lumpy isosurface
  of about a million triangles, with lighting painted into the texture, painted-on
  eyes and teeth, and hair fused into a shell. Use it as the shape and colour
  source; build the deliverable on a clean base.
- **Regenerate rather than polish** when the likeness gap is large. Polish only
  what a new generation will not fix.
- **Generator habits survive input edits.** A feature the generator adds on its
  own (a pout, a scowl, fused hair) comes back after you edit the input image. Fix
  it in geometry or texture instead.
- **Seeds and sampler settings do not buy likeness.** Seed sweeps returned results
  within noise of each other.
- **Scores are coarse.** Large differences are real; changes inside the measured
  noise are not. Compare candidates in pairs with shared camera jitter
  (`face_screen.py`), and look at the sheet every time.

## Route by deliverable

| Deliverable | Route | Cost (Tripo, Oct 2026) | Notes |
|---|---|---|---|
| `face-rig` (default for a character seen up close) | **Clean base.** Generate the likeness source (image-to-3D, finest geometry). Fit a rig-ready base character (Character Creator 5) to its outline, wrap the base onto it (`scripts/wrap/`), bake the generated colours onto the base's textures with clean-up, import the wrap into CC5 as a morph, set materials and export (`scripts/cc5/`) | 60 credits | Clean topology, real eyes, teeth and lashes, facial blendshapes and visemes, a naked base for a later clothing layer. Hair and outfit are separate layers. CC5 must run on the user's logged-in desktop; when it cannot start, end `WAITING` |
| `rigged-animated` | Image-to-3D, then auto-rig (`tripo.py rig-check`, `rig`) and presets (`retarget`), as GLB, repaired with `fix_rig_materials.py` | about 95 | Body skeleton only. Not clean at close range: use only when the character is seen small |
| `likeness-only` | Image-to-3D: finest geometry (`--geometry-quality detailed`), detailed texture | 60 | Same caveat |

**Choosing the base.** Use the project's bases if it names them. Otherwise, a
neutral female or male base matching the art's body type. A stylized ("toon")
base suits cartoon proportions; semi-realistic art takes the neutral base.

**Animation on the clean base.** The base's standard skeleton plays any clip made
for that skeleton family: facial curves bind by name, body motion retargets.
Preview with `preview.py --anim CLIP`.

**Reference views.** A head sheet that agrees with the full-body art is the
biggest single likeness lever: generate the head from its views (multiview) and
use it as the head's shape source. When the two disagree, `governs_face` decides.

**Moderation.** Image-to-3D services may refuse revealing art (Tripo code 2008;
nothing is charged). The refusal is not deterministic: resubmit the identical
request up to three times. After that, end `WAITING` with the exact step for the
user (for example, export from the service's web app). An existing, more covered
reference the user drew may be used if the brief lists it. Never edit the art.

## Fix by gap

| Gap (how it shows) | Fix | Check with |
|---|---|---|
| Outline or proportions off | Fit the base's pose and body sliders to the source's silhouettes before wrapping (`scripts/cc5` step `fit_body`, about 30 s); regenerate the source if it is off | `fit_body` overlay; silhouette gate |
| Face reads as someone else (`LOOKALIKE` or `FAIL`) | Landmark pairs in the wrap (eyes, nose, mouth, jaw); for an image-to-3D deliverable, landmark-guided deformation | `face_screen.py`, then the gate |
| Faceted silhouette (jaw, ears, fingers) | Export at subdivision level 2, the face-rig default (`export_fbx_unity`; `"subdivision": 1` stays available). On a CC5 body level 1 left 18% of edge length faceted at `inspect` scale (rule: 5%), level 2 0.6%, with 4x the vertices (225k body), all 148 body blendshapes and a 81 MB FBX | Clean check: faceting; `fbx_check.py --level 2` |
| Colour step along a UV seam or tile border (neck, hand, inner leg) | Match colour across every welded seam in the bake, per vertex and per texel along each edge (`wrap.py` `seam_band_px`): the vertex pass alone left a projected stroke running along the inner-leg seam at delta-E 10 | Clean check: uv_seams |
| Seam steps only on the level-2 FBX (finger webs, inner eye corners) | Run the texel seam pass on the subdivided UV layout too (`wrap.py` `seam_subd_glb` = the untouched base's level-2 `_rest.glb`; see `scripts/cc5/README.md`): there the seams curve a few texels away from the cage's | Clean check on the FBX: uv_seams |
| Painted finger or toe gaps, wrist creases, smoky lids, nostril spots, armpit seams, invented detail on the legs' backs | Graft the base's own skin into those parts (`wrap.py` `graft_parts`; add `legs_back` when the art shows only the front). It is tone-matched and blended before the seam pass. On a bodybuilder it removed the painted gaps, a lid band, a nostril spot, an armpit seam and a dot lattice on one calf; with the subdivided seam pass the clean check had no hard FAIL left | Clean check: spurious edges, uv_seams; reviewer |
| Accessories, tear streaks or a hairline painted onto skin | Exclude them from the projection and fill from neighbouring skin on the surface. Keep face markings the reference art really shows (`wrap.py` `face_paint=keep`): removing designed markings cost about 0.01 of face likeness on a character that has them | Clean check: spurious edges; reviewer |
| Painted body hair or face markings the art shows flood the clean check | Design, not a defect: declare them (`clean.py --design 'body hair=torso front,hips front,arm,leg front'`); their texture findings become one report per region. Declare only what the art shows | Reviewer, once per region |
| Round trip drifts from the wrap: limbs swung, feet apart, silhouette drops after CC5 | Pose with skin rotations (`fit_body` writes them; `pose_reference` upgrades an older pose file): keys from the stance swung a refit morph's legs 3-6 deg. Then measure with `correct_target.py` before correcting: a morph usually needs none | `correct_target.py` `error_by_band` (2-3 mm); gate |
| Hands or feet smaller or turned against the art after the round trip | `make_target.py` moves them by a rigid similarity (default `--extremities similarity`, scale 0.8-1.25); translation alone left a bodybuilder's 16-18% small | Gate silhouette at the hands and feet |
| Back faces or folds after a posed-error correction (armpits, crotch) | `correct_target.py` smooths the correction and guards folds (`--smooth 10 --max-turn 30`) | Clean check: backfaces; the step's `fold_guard`; `check.py` flips |
| Hair, brows or beard float or sink in the gate composite | `wrap.py composite --onto` fits the dressing to the model's head (`onto_align head`, default) | Gate head render; tier-1 |
| Visible self-intersections at the lips, toes, glutes or inner thighs | Depth decides (user tolerance, 2026-10-26). Pressed contact up to 1 mm deep (p95) reports as `piercing_contact`: check its crops under `## Contact`. Contact the untouched base already has (CC5 level 2: inner eye and mouth corners) is base design with `--base`. A deeper `FAIL` is poke-through the build added: on the clean-base route run `scripts/cc5/resolve_contacts.py` on the morph target (legs and toes by default, lips opt-in); otherwise reshape what overlaps (inner thigh or glute volume, stance, lip fullness, toe spread). Re-run with `--prev`. A bodybuilder's toes were contact at 0.5-1.0 mm. Its lip line (1.4 mm), big toes (1.6 mm), glute cleft (2.4 mm) and inner thighs (20 mm) failed; after `resolve_contacts.py` only contact under 1 mm was left | Clean check: self_intersections, its `depth_mm` and crops |
| `card_alpha` on an FBX | REPORT only: an FBX stores no alpha mode. Set the lash material to alpha test in the engine and check it there | Engine material |
| Lighting painted into the skin (shadows under hair, dark creases) | De-light the bake against the mesh's normals and occlusion | Clean check: baked lighting |
| Garment ghosts or blotches where clothes or hair were removed | Fill from surrounding projected skin, not a flat base-skin colour | Reviewer |
| Grey or wrong-coloured irises; matte corneas | Set the iris colour from the art on the eye shader; keep the cornea glossy and clear | Clean check: eyes and materials |
| The base's own muscle relief (abs, pecs) where the art has none | Replace or neutralize the base's skin normal map | Reviewer |
| Teeth or tongue showing through closed lips | Keep teeth and tongue rigid with their socket; check in the engine pose | Clean check: eyes and mouth |
| Holes, flaps, folds, shards, blobs (image-to-3D meshes) | `patch.py`: rebuild a declared region, every byte outside identical | `check.py`; clean check |
| Wet or plastic look | Roughness and specular, not base colour | Clean check: materials |
| Fused fingers or limbs in the source | Regenerate from a clearer pose before building | Structural checklist |

Work the largest gap first. One idea per turn: write one parameterised edit and
sweep it (`sweep.py`), rather than one attempt per turn.

## Plateau and escalation

After `plateau_rounds` rounds (default 3) without a gain beyond noise, change
level instead of trying again:
1. regenerate the source with stronger settings or more views;
2. change the input: a cleaner pose, a higher-resolution crop, a view the user
   already made;
3. stop with `STOPPED`, delivering the best result and the reason.

## Never

- Sweep seeds or tune generator settings to chase a score.
- Alter reference art to get past moderation.
- Calibrate thresholds from the project's own 3D models or their renders.
- Edit thresholds, tolerances, calibration files or references to turn a verdict.
- Claim a milestone without its sheet, or "clean" without the clean check.

## Measuring in an unattended run

- Write the gate config from the `character-measurement` example. Pass the
  front axis explicitly and with `=` (`--front-axis=-Y`): Tripo API exports face
  +X; check any other file with a render before gating.
- Reuse an existing calibration only when it came from 2D art of a similar style
  at a similar face size. Otherwise the face gates stay `REPORT` and the visual
  check decides. Spend at most 30 minutes on calibration in an unattended run.
- Without calibration, likeness acceptance means a gain over the first result
  beyond noise, plus the visual check agreeing with the sheet.
- Run `clean.py` at every milestone with `--prev` set to the previous one, so
  fixes show as removed findings and regressions as new ones. Hard `FAIL`s gate
  directly; `NEEDS_REVIEW` findings count only once a fresh reviewer confirms them
  and a second agent fails to refute them.
- On the clean-base route, also pass `--base` with the untouched base exported
  the same way (same subdivision level, bind pose; once per base per run).
  Skin contact the base already has (lips, eye corners, toes, creases) is the
  base's design and only reports; only intersections the build adds fail.
