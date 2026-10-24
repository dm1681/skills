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
| `steps/*.py` | CC5 | Step templates; each docstring lists its `ARGS` and `RESULT` |
| `usd_to_glb.py`, `fbx_check.py` | Blender | Posed USD to GLB; FBX checks |
| `make_target.py`, `transplant_key.py`, `correct_target.py`, `tint_iris.py` | uv | Offline helpers (see their docstrings) |
| `cc5mesh.py` | uv | Shared OBJ/GLB reading, matching, rigid-part code |
| `selftest.py` | uv | Offline tests with known answers |

Set `CC5RUN_DIR` (the work folder: inbox, done, log, heartbeat, session state) or pass
`--dir`; set `CC5_EXE` or pass `--exe` when CC5 is not under `%ProgramFiles%`.

## Round trip

Run the steps with `cc5run.py step NAME --args ARGS.json` (or several at once with
`cc5run.py plan PLAN.json`, a JSON list of `{"step": NAME, "args": {...}}`). Each prints
JSON with `status`, the log tail and the step's `RESULT`. Use absolute paths everywhere.

1. **Export session.** `step export_base` on the base `.ccAvatar` with `out_dir` and
   `name`, and `step posed_readback` on the same avatar and pose (`out`: the base readback
   for step 4). For the gate's level-1 GLB add `"posed_usd_subdiv": 1`.
   Done when RESULT lists `<name>_bind.obj`, `<name>_keyed.obj` with its `.ObjKey`, and
   `<name>_posed.usd`.
2. **Offline.**
   - `blender -b --factory-startup -P usd_to_glb.py -- POSED.usd POSED.glb`
   - wrap POSED.glb onto the source shape (`../wrap/`): the wrapped GLB keeps POSED.glb's
     materials, UVs, frame and units, with only positions moved
   - `uv run make_target.py --bind BIND.obj --posed POSED.glb --wrapped WRAPPED.glb --out TARGET.obj --report R.json`
   - `uv run transplant_key.py KEYED.obj TARGET.obj TARGET_K.obj --bind BIND.obj`
   - `uv run tint_iris.py --obj BIND.obj --color "#rrggbb" --out IRIS_DIR --json IRIS.json`

   Done when TARGET_K.obj and TARGET_K.ObjKey exist, make_target's report shows every vertex
   matched except the eye occlusion and tear line, `unit_scale_obj_per_glb` near 100, and
   one `eyes` entry per eye.
3. **Shaping session.** `step build_morph` (avatar = the same base file, `target_obj` =
   TARGET_K.obj, `morph_name`, `iris` from IRIS.json, `normal_maps`, `strip`, `renders`,
   `save`), then `step posed_readback` on the saved avatar. The runner relaunches CC5 first
   because step 1 exported. Done when `RESULT.slider.weight` is 1, the `.ccAvatar` exists,
   and the renders show the shape and the irises.
4. **Correct (optional).** `uv run correct_target.py --bind BIND.obj --target TARGET.obj --posed POSED.glb --wrapped WRAPPED.glb --readback-base BASE.json --readback-result RESULT.json --out TARGET2.obj`,
   then `transplant_key.py` and `build_morph` again with a new `morph_name`. Stop when the
   report's error p90 stops dropping.
5. **FBX last.** `step export_fbx_unity` (avatar = the saved file, `out`; SubD 1 and
   ResetBoneScale by default), then
   `blender -b --factory-startup -P fbx_check.py -- OUT.fbx PREFIX --ref-obj MORPHED_BIND.obj --iris "#rrggbb" --base-verts N`
   (MORPHED_BIND.obj: `export_base` of the saved avatar with only `bind_obj`; N: level-0
   body vertices, `RESULT.body_verts` of step 1). Done when `missing_cc_bones` is empty,
   `bones_with_scale` is 0, no iris is `grey`, teeth and tongue are 0% visible from the front,
   eye offsets are within 0.5 mm of the reference, bind-pose mismatches are 0, and
   `subdivision_ratio` is about 4.
6. `cc5run.py stop`.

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
- **Subdivision.** `RIAvatar.SwitchSubdivMeshLevel(1)` makes every exporter write level 1
  on a CC3+ base, although `GetMaxSubdivMeshLevel()` reads 0 (no HD levels). The smooth-mesh
  setting with `bBakeSubdivision`/`EnableBakeSubdivision` changed nothing. A level-1 USD holds
  each mesh twice (level 0 and `<mesh>_0`); `usd_to_glb.py` keeps the finer copy. Switching back
  to 0 leaves the session's level-0 mesh slightly smoothed: export level 0 first and never
  save after a switch. Make the morph target from level 0 (it must match the key).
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
  move with their wrist or ankle band. Both `make_target.py` and `correct_target.py` do this.
- **Dialogs block silently.** Element loads open modal dialogs (hair "Replace / Add"); the
  helpers load in `SetSilentMode(True)`. A bridge that stops ticking while idle usually means
  a dialog: `cc5run.py snap`, then `press`.
- **Pose.** Keys are built from an identity transform and take effect after a render.
  A `.ccAvatar` keeps sliders and textures but not pose keys, so steps take a pose spec
  (`base_build` writes `<save>.pose.json`). Readbacks and posed exports need the same pose:
  the base readback matched its USD export to 0.0 mm.
- **FBX crashes.** Scripted FBX exports have crashed CC5 2-15 s after returning (the file was
  complete); none of five did on 2026-10-24. The grace watch and auto-restart cover it; put the
  FBX last in a session.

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

## Self-test

`uv run selftest.py --out DIR [--obj BIND.obj]` checks make_target, transplant_key,
correct_target and tint_iris against known answers on a procedural CC5-like mesh, or on a
real bind OBJ. Exit code 1 on any failed check.
