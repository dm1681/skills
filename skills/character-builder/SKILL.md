---
name: character-builder
description: Build a 3D character from reference art toward a stated goal and budget without supervision - choose a route, generate, measure, improve, rig, animate, preview and report, stopping only at a defined end state. Use when asked to build, make or rebuild a 3D character from an image or character sheet, when a /goal names this skill, or when continuing an unfinished character build.
version: 0.1.0
---

# Character builder

Turns reference art into a built 3D character while the user is away. The user
sets a goal; this skill picks the route, does the work, measures it with the
`character-measurement` skill, and stops only at an end state. Everything
specific to a project or a character comes from files the project provides,
never from this skill.

## Ground rules

- **Never block on a question.** Use the default (the brief, then the project's
  defaults, then [references/intake.md](references/intake.md)), list it under
  "Defaulted" in `status.md`, and keep going. The user reviews defaults at the end.
- **The yardstick is not yours to change.** Measure with `character-measurement`
  as it says. Never edit thresholds, calibration, references or tolerances to turn
  a verdict, and never calibrate from the project's own 3D models.
- **Spend deliberately.** Check the balance before a paid call, log every call to
  the run's ledger, and stop at the budget.
- **Never alter reference art to get past content moderation.** Resubmit the
  identical request up to three times; after that it is a step for the user.
- **Evidence over claims.** Every kept change has before and after renders and
  scores. A "done" without images is not done.

## End states

The first line of `status.md` holds the state. A `/goal` for this skill ends on
these three; anything else means work continues.

| State | When | Deliver |
|---|---|---|
| `DONE` | The deliverable exists and the brief's acceptance holds | Files, sheets, scores, cost |
| `STOPPED` | Budget (credits or hours) spent, or a plateau: three improvement rounds with no gain beyond measured noise | The best result so far, and why it stopped |
| `WAITING` | The next step needs the user (an export from a web app, a login, a purchase) and no other useful work remains | The exact step, and everything built so far |

## Steps

1. **Brief.** Read the project's character defaults (its `AGENTS.md` names the
   file) and any brief that already exists for this character. Write `brief.yaml`
   in a new run folder per [references/intake.md](references/intake.md). Done when
   every field has a value or a listed default, and `status.md` shows `WORKING`,
   the start time and the budget.
2. **Route.** Choose the route from the deliverable and the art per
   [references/playbook.md](references/playbook.md). Done when `status.md` names
   the route, its expected cost and its milestones.
3. **Generate.** Make the first model with the strongest settings the route names;
   never sweep seeds. Done when the model file exists and its provenance and
   credits are in the ledger.
4. **Measure.** Write the character's gate config and run the generated-stage gate
   (`character-measurement`). Done when the stage folder holds `summary.json` and
   `scripts/report.py` has written the milestone sheet.
5. **Improve.** Work the largest gap first with the playbook's fix-by-gap table and
   [references/tools.md](references/tools.md). Search in code (sweeps, face screen)
   and run the full gate at milestones only. Keep a change only when it beats the
   best so far by more than the noise and the sheet looks better. Done when the
   acceptance holds or the plateau rule fires.
6. **Rig and animate.** Rig the kept model and add the brief's animations, as GLB.
   Repair the result with `scripts/fix_rig_materials.py` (Tripo's rig output puts
   the colour map in the normal-map slot), then write the engine FBX from the
   repaired GLB with `scripts/export_fbx.py`. Done when `scripts/preview.py` shows
   every animation moving with a humanoid skeleton, and the repaired GLB's gate
   scores match the kept model's within noise.
7. **Report.** Final sheet, the files, scores (naming every gate that stayed
   `REPORT`), credits and hours spent, the "Defaulted" list and the next steps you
   recommend. Set the end state, send the sheet, notify the user once.

## Reporting while away

- Update `status.md` at every milestone: the state, what changed, scores in plain
  words, spend so far, the next step. Never work more than 60 minutes without an
  update.
- Send each milestone sheet to the user with the host's file-sending tool, marked
  proactive, when there is one.
- Send a push notification only at an end state.

## Scripts

| Script | Job |
|---|---|
| `scripts/report.py` | Milestone sheet (reference beside the gate renders and overlay, scores in plain words) and the matching `status.md` section. |
| `scripts/preview.py` | Inside Blender: frames of each animation and a turntable of a rigged FBX or GLB as one sheet, plus a check that the animation moves and a list of the bones. |
| `scripts/fix_rig_materials.py` | Restores a rigged GLB's normal and metallic-roughness maps from the GLB it was rigged from (standard library only). |
| `scripts/export_fbx.py` | Inside Blender: an engine-ready FBX (armature, mesh, animation, embedded textures) from a rigged GLB. |

Generation, rigging and measuring run on the `character-measurement` skill's
scripts (`tripo.py`, `gate.py`, `sweep.py`, `face_screen.py`, `check.py`,
`patch.py`, `fit.py`): see [references/tools.md](references/tools.md).
