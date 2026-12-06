# CC5 side of the clean-base route

Unattended Character Creator 5 automation for the round trip: export CC5's base, bring
a wrapped shape back as a morph slider, set materials, export a Unity FBX. Works on any
character built on CC5's base topology; every path comes from arguments or JSON.

Needs Windows, CC5 (tested on 5.13.2031), the user logged in on an active desktop
(console or a connected RDP session), Blender for the two Blender scripts, and `uv`
for the numpy helpers (`uv run SCRIPT`). `cc5run.py` needs only the standard library.

| File | Runs in | Job |
|---|---|---|
| `cc5run.py` | any Python | Starts, drives and stops CC5; watchdog; relaunch policy; UI dialogs |
| `bridge.py`, `cc5lib.py` | CC5 | Copied into the work folder at start: the script runner and the helpers every step gets |
| `cc5_ui.ps1` | user desktop | UI Automation (press a dialog button, screenshot), started by `cc5run.py` |
| `steps/*.py` | CC5 | Step templates; each docstring lists its `ARGS` and `RESULT` (`pose_reference` records a pose as skin rotations) |
| `usd_to_glb.py`, `fbx_check.py` | Blender | Posed USD to GLB; FBX checks |
| `silhouette_target.py` | uv | Front and side silhouette masks of the source model, for the `fit_body` step |
| `make_target.py`, `resolve_contacts.py`, `transplant_key.py`, `correct_target.py`, `tint_iris.py` | uv | Offline helpers (see their docstrings) |
| `cc5mesh.py` | uv | Shared OBJ/GLB reading, matching, rigid-part code |
| `selftest.py` | uv | Offline tests with known answers |

Set `CC5RUN_DIR` (the work folder: inbox, done, log, heartbeat, session state) or pass
`--dir`; set `CC5_EXE` or pass `--exe` when CC5 is not under `%ProgramFiles%`.

## Round trip

Run the steps with `cc5run.py step NAME --args ARGS.json` (or several at once with
`cc5run.py plan PLAN.json`, a JSON list of `{"step": NAME, "args": {...}}`). Each prints
JSON with `status`, the log tail and the step's `RESULT`. Use absolute paths everywhere.

0. **Fit the base** (a generic base such as `Neutral_M`; skip it for a base already built
   for this character). The wrap's first stage reaches about 80 mm, so a different arm
   pose or build is beyond it.
   - `uv run silhouette_target.py SOURCE.glb MASKS.npz --front-axis=+X --preview MASKS.png`
   - `step fit_body` (`avatar` = the base, `masks`, `save` = FITTED.ccAvatar): pose (upper
     arms, thighs) then CC5 body sliders on the front and side silhouettes, about 30 s. It
     writes FITTED.pose.json beside the avatar, with the keys and the pose's skin
     rotations: pass that as `pose` to every later step. A pose file without
     `skin_rotations` (older runs) needs `step pose_reference` first (avatar = the base
     the wrap's posed export came from, `pose`, `out`), or the morph poses differently
     from the base (see the Pose trap).

   Done when RESULT shows the IoU rising (Neutral_M to a bodybuilder: front 0.45 to 0.89,
   side 0.71 to 0.85) and FITTED.fit_final.png (white both, red source only, cyan avatar
   only) shows only thin rims. From here, "the base" means FITTED.ccAvatar.
1. **Export session.** `step export_base` on the base `.ccAvatar` with `out_dir`, `name` and
   `pose`, and `step posed_readback` on the same avatar and pose (`out`: the base readback
   for step 4). Done when RESULT lists `<name>_bind.obj`, `<name>_keyed.obj` with its
   `.ObjKey`, and `<name>_posed.usd`.
2. **Offline.**
   - `blender -b --factory-startup -P usd_to_glb.py -- POSED.usd POSED.glb`
   - wrap POSED.glb onto the source shape (`../wrap/`, `--base POSED.glb --base-front=-Y`).
     WRAPPED.glb below is `WS/handoff/wrapped_posed.glb`: the wrap in POSED.glb's own
     world and units. The wrap's `out/naked*.glb` are in the source's world and do not fit
   - `uv run make_target.py --bind BIND.obj --posed POSED.glb --wrapped WRAPPED.glb --out TARGET.obj --report R.json`
   - `uv run resolve_contacts.py --ref BIND.obj --obj TARGET.obj --out TARGET_R.obj --report RC.json`
     separates skin the wrap pressed through skin in the bind pose (inner thighs and glute
     cleft, neighbouring toes; `--pairs lips` is opt-in). On a bodybuilder it moved 1215
     cage vertices (max 14 mm) and clean.py's poke-through FAILs (thighs 20 mm, glute cleft
     3.5 mm, toes 1-2 mm) became contact under 1 mm. Use TARGET_R.obj as TARGET below
   - `uv run transplant_key.py KEYED.obj TARGET_R.obj TARGET_K.obj --bind BIND.obj`
   - `uv run tint_iris.py --obj BIND.obj --color "#rrggbb" --out IRIS_DIR --json IRIS.json`
     (the colour: `iris_srgb` in the wrap's `handoff/handoff.json`)

   Done when TARGET_K.obj and TARGET_K.ObjKey exist, every pair in RC.json ends at
   `max_depth_mm` 0, make_target's report shows every vertex
   matched except the eye occlusion and tear line, `unit_scale_obj_per_glb` near 100, one
   `eyes` entry per eye, and `extremities` with a scale and rotation per hand and foot (a
   bodybuilder's: 1.18 and 11 deg for the hands, 1.16 and 5 deg for the feet).
3. **Shaping session.** `step build_morph` (avatar = the same base file, `target_obj` =
   TARGET_K.obj, `morph_name`, `iris` = the IRIS.json path, `skin_diffuse` = the wrap's
   `textures/Std_Skin_*_Diffuse.png`, `normal_maps`, `strip`, `renders`, `save`), then
   `step posed_readback` on the saved avatar. The runner relaunches CC5 first because
   step 1 exported. Done when `RESULT.slider.weight` is 1, the `.ccAvatar` exists, and the
   renders show the shape and the irises.
4. **Measure, then correct only if needed.** `uv run correct_target.py --bind BIND.obj --target TARGET.obj --posed POSED.glb --wrapped WRAPPED.glb --readback-base BASE.json --readback-result RESULT.json --out TARGET2.obj`
   (both readbacks posed with the same skin-rotation pose file) reports `error_by_band`.
   With skin-rotation posing a bodybuilder morph matched its wrap to 2-3 mm p50 in every
   band; the rest was the hands and feet, which make_target keeps rigid on purpose
   (correct_target gives them their wrist or ankle band's error, not their own). Then
   skip the correction. Correct only a residual the gate shows: `transplant_key.py` and
   `build_morph` again with a new `morph_name` (another library slider file), and keep
   the morph whose dressed posed export scores better at the gate (step 6). The step
   smooths the correction (`--smooth`, 10 rounds) and guards folds (`--max-turn`, 30
   deg): on the dry run's inputs the old step flipped 66 skin faces at the armpits,
   crotch and fingers (the back faces clean.py found); the guarded one flips none
   beyond 3 needle triangles. Earlier "corrections" mostly undid a posing error: the
   legacy-keyed readback swung the legs 3-6 deg, and correcting that moved the
   deliverable's shins 3 cm in the bind pose.
5. **FBX last.** `step export_fbx_unity` (avatar = the saved file, `out`; subdivision 2,
   the eye overlays and ResetBoneScale by default; `"subdivision": 1` stays available,
   `"eye_overlays": false` drops the tear line and eye occlusion), then
   `blender -b --factory-startup -P fbx_check.py -- OUT.fbx PREFIX --ref-obj MORPHED_BIND.obj --iris "#rrggbb" --base-verts N --level 2`
   (MORPHED_BIND.obj: `export_base` of the saved avatar with only `bind_obj`; N: level-0
   body vertices, `RESULT.body_verts` of step 1). Done when `missing_cc_bones` is empty,
   `bones_with_scale` is 0, no iris is `grey`, teeth and tongue are 0% visible from the front,
   eye offsets are within 0.5 mm of the reference, bind-pose mismatches are 0,
   `subdivision_ok` is true (ratio about 16 at level 2), and `eye_overlays` lists
   CC_Base_TearLine and CC_Base_EyeOcclusion.
6. **Measure.** The FBX shows CC5's bind pose, not the reference's stance, and has no hair
   or clothes, so gate a posed, dressed export: `step export_base` on the saved avatar with
   the skin-rotation `pose`, `"posed_usd": false, "posed_usd_subdiv": 2` (and `bind_obj`
   for step 5's `--ref-obj`), `usd_to_glb.py` on the `_posed_sd2.usd`, then
   `wrap.py composite WS --onto POSED_SD2.glb --out DRESSED.glb` (it fits the dressing to
   the model's head first: the export sat 10 mm behind and 2-5 mm below the wrap) and
   `gate.py run CONFIG --stage generated --run RUN --mesh DRESSED.glb --front-axis=-Y`
   (absolute scores; compare them with the wrap's own `out/dressed.glb` gated the same way,
   which is what the round trip can at best keep). Gating the naked model against art
   with hair fails for the wrong reason: the full-body shot is framed on the silhouette's
   top row, so a bald head scales the whole body up (silhouette IoU 0.76 naked, 0.88
   dressed, same model). Run `clean.py` on the FBX itself (it converts it to a rest-pose
   GLB), with `--design` for what the art shows (body hair, face markings) and `--base`
   with the untouched base exported the same way (below), so the skin contacts CC5's base
   already has are base design and only the ones the build adds can FAIL.

   **The untouched base for `--base`.** Export it once per base and subdivision level and
   keep it in the run folder (`RUN/cc5/base_<base>_sd<N>/`); later clean runs reuse it.
   Use the base template the route started from (`Neutral_M.ccAvatar` under
   `C:/Users/Public/Documents/Reallusion/Reallusion Templates/Actor/Character/Base/`), not
   FITTED.ccAvatar, whose body sliders already carry the build. Use step 5's export step
   and arguments, with only `avatar` and `out` changed. Create no slider and save nothing:
   ```
   cc5run.py --dir WORK step export_fbx_unity --args '{"avatar": ".../Neutral_M.ccAvatar",
       "out": "RUN/cc5/base_neutral_m_sd2/neutral_m_sd2.fbx", "subdivision": 2}'
   clean.py run OUT.fbx --out DIR --base RUN/cc5/base_neutral_m_sd2/neutral_m_sd2.fbx ...
   ```
   The export keeps Neutral_M's `Boxers`. clean.py ignores them, because they have no
   skin. It matches CC_Base_Body and the other meshes by vertex index. Done when
   `checks.self_intersections.base.meshes.CC_Base_Body.matched` is true. If the vertex
   counts differ (another subdivision level, eye overlays dropped in only one export,
   another base), clean.py records why and judges the self-intersections as it does
   without `--base`. On 2026-10-26 a cold start took 61 s, and the export took 77 s
   (LoadFile 25 s, ExportFbxFile 46.5 s).
   The same export serves the bake twice. `clean.py run` on it (a control run, e.g.
   `--out RUN/cc5/base_neutral_m_sd2/clean_control`) writes `neutral_m_sd2_rest.glb`: give
   that to the wrap as `seam_subd_glb`, so the bake also levels colour across the level-2
   UV seams (subdivided UVs depend only on the topology, so the base's file gives the same
   layout as the character's). Its `neutral_m_sd2.fbm/` holds the base's own
   `Std_Skin_*_Diffuse.png`, the wrap's `graft_textures`. The control run is also worth
   reading: the untouched Neutral_M fails 13 hard checks of clean.py (knuckle creases,
   inner-eye seams, texel magnification, baked lighting).
   A bodybuilder test character (Neutral_M): the wrap's own composite scored silhouette IoU 0.933
   and tier-1 DreamSim 0.129; the round trip went from 0.887 / 0.127 (legacy keys, one
   correction, level 1) to 0.914 / 0.129 (skin-rotation pose, no correction, similarity
   hands and feet, head-aligned dressing, level 2). What is left is the thumbs (the art's
   thumbs lie along the hand, CC5's rigid hands keep their own finger pose) and about
   1.5 mm of subdivision shrink on the limbs (the level-2 surface lies 0.7 mm p50, 2.2 mm
   p90 inside the cage; pre-compensating the cage by its Catmull-Clark limit flipped 85
   more faces at fingers, toes and lips, so it was not adopted).
7. `cc5run.py stop`.

## Runner behaviour

- **Launch.** Agent shells run in session 0 with no desktop, so `start` launches CC5
  through a one-shot interactive scheduled task, deleted once CC5 is up; from inside the
  user's desktop it launches directly. It refuses (exit 3) when no desktop session of the
  user is active, and (exit 4) when a CC5 it did not start is running, which it never touches.
- **Recovery prompt.** After CC5 is killed, the next launch asks "Unsaved project data
  found"; when the bridge has not reported 25 s after launch, `start` presses its Cancel.
- **Watchdog.** `send`/`step`/`plan` wait for the script's `__STATUS__` line and kill CC5
  when the working set passes `--mem-gb` (24), when the heartbeat stops for `--hb-timeout`
  (90 s) while idle, or when a script runs past `--wait` (900 s, with a screenshot). The
  JSON `status` names which: `KILLED_MEMORY`, `KILLED_HEARTBEAT`, `KILLED_TIMEOUT`, `CRASHED`.
  A dead CC5 is started again by the next send.
- **Kinds.** Each step declares `export`, `shaping` or `neutral`; a script of yours declares
  it on its first line (`# cc5run ... kind: shaping`) or with `--kind`. Before a shaping
  script in a session that exported, the runner relaunches CC5 (about a minute;
  `--relaunch-policy never` switches it off; see the first trap). After an export it watches
  CC5 for `--grace` seconds (20) for a crash.
- `status` shows processes, heartbeat, recent history and desktop sessions; `snap` takes a
  screenshot and lists CC5's windows, buttons and texts; `press BUTTON --text TEXT` answers
  a dialog.

## Traps

- **RLPy pairs never stop iterating.** `FloatPair`, `RRangePair` and the other pair
  proxies answer `__getitem__` for every index, so `list(sh.GetShapingMorphMinMax(id))`
  loops forever while memory climbs about 30 GB a minute. Earlier sessions read this as
  "shaping calls hang after an export". The bridge gives these classes a real iterator;
  elsewhere read them by index (`cc5lib.pair`). With that fixed, CreateSlider, full slider
  scans, weights and MinMax ran after OBJ, USD and FBX exports in one session.
- **CreateSlider needs the key.** It returns Success and does nothing unless
  `SetTargetMorphChecksumFilePath` points at the `.ObjKey` of a `GenerateDrmProtectedFile`
  export from the same avatar file the slider is created on. That export has no
  materials: build the target on the bind OBJ, then `transplant_key.py` it.
- **Sliders land in CC5's library.** CreateSlider writes
  `<timestamp>_<name>.ccCustomSlider` into the custom Avatar Control folder (not to its
  output path) and the file stem is the slider id; reruns pile up there. New sliders sit at
  weight 0 in category `Actor/Body/Actor/Body/Custom` with range 0-1. `ReplaceMesh` on
  `CC_Base_Body` makes the body vanish; the morph is the way in.
- **Subdivision.** `RIAvatar.SwitchSubdivMeshLevel(N)` makes every exporter write level N
  on a CC3+ base (1 and 2 tested), although `GetMaxSubdivMeshLevel()` reads 0 before (no HD
  levels). The smooth-mesh setting with `bBakeSubdivision`/`EnableBakeSubdivision` changed
  nothing. A level-N USD holds each mesh once per level (level 0, `<mesh>_0` at level 1,
  `<mesh>_1` at level 2); `usd_to_glb.py` keeps the finest copy. Switching back to 0 leaves
  the session's level-0 mesh slightly smoothed: export level 0 first and never save after a
  switch. Make the morph target from level 0 (it must match the key). Level 2 is the
  face-rig default: level 1 left 18% of the skin's edge length faceted at inspect scale,
  level 2 0.6% (rule 5%), with all 148 body blendshapes and the face rig intact.
- **Bone scale in FBX.** CC5 keeps part of the body shape as bone scale (90 bones on the
  Neutral base). Without `ResetBoneScale` Blender imported the base 5% taller and misplaced
  the jaw region (the earlier "heavier proportions" and "teeth below the lip").
  `EnableBasicBindPose` made no geometric difference.
- **Iris colour has two homes.** CC5 renders the cornea's Digital_Human Eye shader
  (`Iris Color`, `Iris Inner Color`); exports carry the eye and cornea diffuse maps, grey by
  default. `build_morph` sets both from `iris.color` and `iris.maps`.
- **Normal maps.** The base's muscle relief lives in the Normal channel of Std_Skin_Body,
  Arm and Leg; `normal_maps` replaces those by default. The head's detail also sits in its
  shader texture `NormalMap Blend` (`shader_textures`).
- **Rigid parts.** Eyes follow their lid ring by translation and scale only (rotating them or
  fitting the socket's affine map lifts the irises), the tear ducts and lashes near them ride
  along, teeth and tongue follow a similarity of the skin around the mouth, and hands and feet
  move rigidly: in `make_target.py` with the similarity (scale 0.8-1.25) that best fits the
  wrap's hand or foot (a translation alone left a bodybuilder's hands and feet 16-18% too
  small and 5-11 deg off), in `correct_target.py` with their wrist or ankle band's error.
- **Dialogs block silently.** Element loads open modal dialogs (hair "Replace / Add"); the
  helpers load in `SetSilentMode(True)`. A bridge that stops ticking while idle usually means
  a dialog: `cc5run.py snap`, then `press`.
- **Pose.** A Layer key rotates a bone from CC5's rest stance (local = key x rest) and takes
  effect after a render. The stance is not the bind pose the skin is bound to
  (`BasisTransform`): the base's thighs stood 1.4 deg off it, its feet 4 deg. Morphing with
  `AdjustBonesToFitMorph` refits the bind but not the stance (the thighs' offset became 3.3
  deg, 6 deg after one correction), so the same keys swung the morph's legs 3-6 deg further
  than the base the wrap was made on: feet 3.6 cm out and 5 cm forward, the "lower-leg
  offset", silhouette IoU 0.933 -> 0.887. Pose files therefore carry skin rotations (posed
  world rotation x inverse bind world rotation per bone, what the mesh follows):
  `fit_body` writes them, `pose_reference` adds them to an older file, and `apply_pose`
  keys every bone to reproduce them (the log reports the worst bone; twist bones without a
  Layer control stay 2 deg off). With them the morph matched the wrap to 2-3 mm. A
  `.ccAvatar` keeps sliders and textures but not pose keys, so steps take a pose spec.
  Readbacks and posed exports need the same pose: the base readback matched its USD export
  to 0.2 mm p50.
- **Morph placement.** CC5 places a morphed avatar off the target's frame: the bind mesh came
  out 2 cm behind the target as a whole (about the feet's displacement), the posed export
  10 mm behind and 2-5 mm below the wrap. The deliverable does not care (the engine places
  the root); the gate composite does, so `wrap.py composite --onto` fits the dressing to the
  model's head first.
- **FBX crashes.** Scripted FBX exports have crashed CC5 2-15 s after returning (the file was
  complete); none of nine did on 2026-10-24. The grace watch and auto-restart cover it; put the
  FBX last in a session.
- **FBX export to a long path crashes.** On 2026-10-26 `export_fbx_unity` crashed CC5 twice
  writing into a run folder deep in a git worktree (`.../.claude/worktrees/<name>/Tools/
  measure/out/build/<char>/<run>/cc5/...`); the same export to a short scratch folder worked.
  OBJ and USD exports to the long path were fine. Export the FBX (and its `.fbm` texture
  folder) to a short path and copy it into the run folder.
- **Step scripts share one namespace with `cc5lib.py`.** A module-level name in a step
  replaces the helper of that name for the whole script: a step's own `VIEWS` dict broke
  `render()` (`TypeError: can only concatenate str`). Give step globals distinct names.
- **Readbacks without renders.** `GetVertices(True)` takes 3 ms for 14k vertices and shows a
  slider change at once; a pose key shows only after `RGlobal.RenderImage` (0.2 s). Neutral_M
  wears `Boxers` (clothes) and no hair; `FullBodyPart` OBJ exports leave clothes out.
- **Openings at the inner eye corners.** The skin has an open loop (about 6 mm) at each tear
  duct. The tear line and eye occlusion do not cover it (their nearest point is 5 mm from its
  rim); it sits inside the eye pocket, behind the lids and the eyeball, where no outside
  viewpoint reaches it (0 of 44,000 rays over the whole sphere). clean.py reports it as a
  hidden opening (`NEEDS_REVIEW`).
- **Eye overlays.** `export_fbx_unity` keeps CC_Base_TearLine and CC_Base_EyeOcclusion
  (119 and 136 blendshapes at level 2), which CC5's Unity shaders render as the wet lid
  margin and the corner shadow. Anything without those shaders draws them wrong: Blender's
  FBX import shows opaque white lids (`preview.py` and `fbx_check.py` hide them from their
  renders), the glTF studio look faint light arcs. A morph slider does not move them:
  on a bodybuilder whose morph changed the face, they exported 8-12 mm off the skin
  (untouched base: 1-2 mm), and no refit call was found. After a morph that changes the
  eyes or brows, measure their distance to the skin and, when they float, export with
  `"eye_overlays": false` (or hide both meshes in the engine).
- **Self-intersections in the base.** The user decided (2026-10-26) that skin contacts
  the untouched base already has are design, so run clean.py with `--base` (step 6). What
  the base has depends on the level. Neutral_M's level-0 bind OBJ had 624 piercing skin
  edges (the closed lips, the inner eye corners, touching toes). Its level-2 Unity FBX
  has 508, all at the inner eye corners and the mouth corners. On a bodybuilder test character
  (level 2), `--base` turned those four contacts into base design (563 edges). These
  stayed new and visible, so FAIL: the full lip line (390 edges, the wrap presses the lips
  together along their length), the toes (8 clusters, 627 edges), and the glutes and inner
  thighs (12 clusters, 234 edges) of the legs-together bind pose. Whether to fix those or
  accept them is the user's decision.

## Measured

2026-10-24, CC5 5.13.2031, Neutral_F base, scheduled-task launch from session 0.

| Action | Time |
|---|---|
| Launch to bridge ready | 37-59 s (recovery prompt pressed within it) |
| First LoadFile / later loads | 34 s / 2-4 s |
| Bind OBJ, keyed OBJ / posed USD | 4 s, 1.3 s / 6-10 s |
| CreateSlider + weight + iris + normals + strip + save | 7-9 s |
| Posed readback | 3-4 s |
| Unity FBX, SubD 1, 2048 textures | 20-29 s |
| Full round trip (`plan`: export, relaunch, morph, readback, FBX) | 2 min 39 s |

Peak working set stayed under 4 GB outside the `list(pair)` trap. The SubD-1 FBX: 56,412
body vertices (14,164 at level 0), 148 body blendshapes at both levels, 101 bones.

2026-10-24, Neutral_M fitted to a Tripo bodybuilder, whole route from a fresh CC5:

| Action | Time |
|---|---|
| Launch / relaunch before the shaping session | 54 s / 50 s |
| `fit_body` (pose, 26 sliders, reload, pose) | 30 s |
| `export_base` (bind, keyed, posed USD) | 14 s |
| `build_morph` / `posed_readback` | 10 s / 4 s |
| `export_base` with `posed_usd_subdiv` 1 / `export_fbx_unity` SubD 1, 4096 textures | 18 s / 33 s (+20 s grace each) |
| `pose_reference` / `posed_readback` with skin rotations | 4 s / 3-5 s |
| `export_base` (bind OBJ, `posed_usd_subdiv` 2) / `export_fbx_unity` SubD 2, 4096 textures, overlays | 20-23 s / 38-40 s (ExportFbxFile 33-34 s; peak 6.7 GB) |

The level-2 FBX: 225,184 body vertices (15.9x level 0; 56,412 at level 1), 148 body
blendshapes, tear line 2,392 vertices / 119 blendshapes, eye occlusion 2,450 / 136, eyes
10,248, teeth 39,518, tongue 4,785 / 37; 284,577 vertices in all, 101 bones, 81 MB (21.6 MB
at level 1) plus a 46 MB .fbxkey. The level-2 posed USD: 21.6 MB, 9 s.

## Self-test

`uv run selftest.py --out DIR [--obj BIND.obj]` checks make_target, transplant_key,
correct_target and tint_iris against known answers on a procedural CC5-like mesh, or on a
real bind OBJ. Exit code 1 on any failed check.
