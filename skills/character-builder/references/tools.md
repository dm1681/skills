# Tools by capability

`CM` is the installed `character-measurement` skill folder and `CB` is this
skill's folder. Python scripts run with `uv run`, which installs their inline
dependencies. Blender runs headless:
`blender -b --factory-startup -P SCRIPT -- ARGS`. Use the Blender executable the
project's defaults name, or `blender` on `PATH`. Pass absolute paths, and check
outputs by modification time and content, never by a script's success message.

| Capability | Command | Notes |
|---|---|---|
| Balance | `uv run CM/scripts/tripo.py balance` | Before any paid call |
| Generate | `uv run CM/scripts/tripo.py image-to-model REF --geometry-quality detailed --out RUN/gen --ledger RUN/ledger.jsonl` | Exports face +X |
| Generate from views | `tripo.py multiview-to-model --front F --left L [--back B] [--right R] --out ...` | `left` means the character's left side |
| Check the model can be rigged | `tripo.py rig-check --task GEN_TASK --out RUN/rig` | `output.riggable`, suggested `rig_type` |
| Rig | `tripo.py rig --task GEN_TASK --spec unity --out-format glb --out RUN/rig` | `--spec` is the engine convention from the brief. Ask for GLB: Tripo's FBX embeds its textures without file extensions |
| Animate | `tripo.py retarget --task RIG_TASK --animation preset:idle --out-format glb --out RUN/rig` | Up to 5 presets per call: idle, walk, run, dive, climb, jump, slash, shoot, hurt, fall, turn |
| Repair rig materials | `python CB/scripts/fix_rig_materials.py RIGGED.glb GENERATED.glb OUT.glb` | Always, after rig or retarget. Tripo puts the colour map in the normal-map slot and drops metallic-roughness, which wrecks lit renders and every likeness score. Afterwards the scores matched the unrigged model exactly |
| Engine FBX | `blender -b --factory-startup -P CB/scripts/export_fbx.py -- REPAIRED.glb OUT.fbx` | From the repaired GLB, never Tripo's FBX |
| Retexture parts | `tripo.py texture --task T --part NAME ...` | Keeps geometry and UVs; the only texture call that does |
| Gate | `uv run CM/scripts/gate.py plan CONFIG`, then `gate.py run CONFIG --stage STAGE --mesh MESH --run RUN [--prev STAGE_DIR] [--front-axis=+X]`, then `gate.py finalize STAGE_DIR` | Read CM's `SKILL.md` before the first gate |
| Face screen | `uv run CM/scripts/face_screen.py ...` | Seconds; pairs candidates with shared camera jitter |
| Render-free checks | `uv run CM/scripts/check.py ...` | Flips, slivers, holes, moves outside a region |
| Parameter sweeps | `uv run CM/scripts/sweep.py ...` | One edit idea, many variants, one contact sheet |
| Topology repair | `uv run CM/scripts/patch.py select / fill / sweep / masks ...` | Bytes outside the patch stay identical |
| Region fit | `uv run CM/scripts/fit.py run ...` | Differentiable; cannot rotate limbs |
| Clean check | `uv run CM/scripts/clean.py run MESH --out STAGE_DIR/clean [--front-axis=AXIS] [--ref ART.png] [--prev PREV/clean] [--display inspect] [--design 'NAME=REGION,...'] [--base BASE.fbx]` | `--base`: the untouched base exported the same way; contact it already has reports, new intersections fail. Hard checks gate; `NEEDS_REVIEW` findings go to a reviewer with CM's `references/clean.md`. MESH may be the FBX deliverable: it is judged as a rest-pose GLB. `--design` declares features the art shows (body hair, face markings): their texture findings are grouped per region and never gate |
| Clean-base route, mesh side | `CB/scripts/wrap/` (see its `README.md`) | Base-to-source wrap, landmark pairs, clean texture bake (seam match per texel, also on the level-2 UV layout; the base's own skin grafted into hands, feet, eyes, nose, temples and unseen skin), iris colour; `composite --onto` dresses the finished character for the gate, fitted to its head |
| Clean-base route, CC5 side | `CB/scripts/cc5/` (see its `README.md`) | Runner (launch, watchdog, relaunch between export and shaping sessions), base fit to the source's silhouettes (`fit_body`, which also records the pose as skin rotations), base export, contact separation in the morph target (`resolve_contacts.py`), morph import, materials, Unity FBX at subdivision level 2 with the eye overlays |
| Animation preview | `blender -b --factory-startup -P CB/scripts/preview.py -- MODEL OUT.png --front-axis=+X [--anim CLIP.fbx] [--frames 8] [--turntable 8]` | Write the axis with `=`. Tripo's rigged files face +X and are about 1 m tall; CC5's Unity FBX faces -Y. `--anim` plays another file's clip on the same skeleton family (a CC5 clip on the clean-base FBX). Also checks the animation moves and the bones map to a humanoid. CC5's eye overlays are hidden from the renders (Blender draws them as white lids) |
| Milestone sheet | `uv run CB/scripts/report.py --run RUN --milestone NAME --stage-dir STAGE_DIR [--clean CLEAN_DIR] [--image PNG ...] [--state WORKING] [--note TEXT]` | Writes `sheets/NAME.png` and a `status.md` section, with the clean check's verdict and contact sheet (`STAGE_DIR/clean` by default) |

**When `uv run` fails** with "trampoline failed to spawn Python child process" or
"untrusted mount point (os error 448)": Windows blocks the directory links uv
makes for its own Python installs in some shells. Point `UV_PYTHON` at a Python
3.12 or later that uv did not install, for that command only. The project's
defaults name one.

CM's `references/` hold the details: `gates.md` (verdicts and escalation),
`calibration.md`, `sweeps.md`, `patches.md` and `fitting.md`.

Project-specific steps, such as scaling and orienting for the engine, importing
into the engine, or tooling for the `face-rig` route, come from the project's
defaults file. This skill names none of them.
