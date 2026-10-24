---
name: character-builder
description: Build a clean 3D character from reference art toward a stated goal and budget without supervision - choose a route, generate, measure likeness and cleanliness, improve, rig, animate, preview and report, stopping only at a defined end state. Use when asked to build, make or rebuild a 3D character from an image or character sheet, when a /goal names this skill, or when continuing an unfinished character build.
version: 0.2.0
---

# Character builder

Turns reference art into a built 3D character while the user is away. The user
sets a goal; this skill picks the route, does the work, measures it with the
`character-measurement` skill, and stops only at an end state. Everything
specific to a project or a character comes from files the project provides,
never from this skill.

## Ground rules

- **Clean at close range is a pass condition of its own.** A character people
  look at up close must be free of holes, faceting, seams, painted-on shading and
  smears, whatever its likeness scores say. Raw image-to-3D meshes are shape and
  colour sources, not deliverables, when the deliverable is seen up close.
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
| `DONE` | The deliverable exists, the brief's likeness acceptance holds, and the clean check passes: no hard `FAIL` and no reviewer-confirmed finding of severity 2 or more | Files, sheets, scores, cost |
| `STOPPED` | Budget (credits or hours) spent, or a plateau: three improvement rounds with no gain beyond measured noise | The best result so far, the open findings, and why it stopped |
| `WAITING` | The next step needs the user (an export from a web app, a login, an app that needs their desktop) and no other useful work remains | The exact step, and everything built so far |

## Steps

1. **Brief.** Read the project's character defaults (its `AGENTS.md` names the
   file) and any brief that already exists for this character. Write `brief.yaml`
   in a new run folder per [references/intake.md](references/intake.md). Done when
   every field has a value or a listed default, and `status.md` shows `WORKING`,
   the start time and the budget.
2. **Route.** Choose the route from the deliverable and the art per
   [references/playbook.md](references/playbook.md). For a character seen up close
   with a face rig, that is the clean-base route. Done when `status.md` names the
   route, its expected cost and its milestones.
3. **Generate.** Make the likeness source with the strongest settings the route
   names; never sweep seeds. Done when the model file exists and its provenance
   and credits are in the ledger.
4. **Build.** Run the route's construction steps (for the clean-base route: base
   fit, wrap, texture bake and clean-up, morph import, export; see
   [references/tools.md](references/tools.md)). Done when the route's output
   model exists in the run folder.
5. **Measure.** Run the stage gate and the clean check (`clean.py`) from
   `character-measurement`. Send the clean check's `NEEDS_REVIEW` findings to a
   fresh reviewer agent with the rubric in that skill's `references/clean.md`, and
   let a second agent try to refute each confirmed finding. Done when the stage
   folder holds `summary.json` and `clean.json` with verdicts, and
   `scripts/report.py` has written the milestone sheet.
6. **Improve.** Work the largest gap first, likeness or cleanliness, with the
   playbook's fix-by-gap table. Search in code (sweeps, face screen) and re-run
   the full checks at milestones only. Keep a change only when it beats the best
   so far beyond noise, adds no new clean finding outside its target, and the
   sheet looks better. Done when the acceptance holds or the plateau rule fires.
7. **Rig and animate.** The clean-base route brings its rig and facial
   blendshapes; play the brief's animations on it. The image-to-3D route rigs as
   GLB, repairs with `scripts/fix_rig_materials.py` and exports with
   `scripts/export_fbx.py`. Done when `scripts/preview.py` shows every animation
   moving with a humanoid skeleton and the rest pose still passes the gate.
8. **Report.** Final sheet, the files, likeness scores (naming every gate that
   stayed `REPORT`), clean-check results with any open findings, credits and hours
   spent, the "Defaulted" list and the next steps you recommend. Set the end state,
   send the sheet, notify the user once.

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
| `scripts/preview.py` | Inside Blender: frames of an animation (the model's own, or another file's with `--anim`) and a turntable, as one sheet, plus checks that the animation moves and the bones map to a humanoid. |
| `scripts/wrap/` | Clean-base route, mesh side: fit a rig-ready base onto the generated model and bake its colours cleanly. Commands in its `README.md`. |
| `scripts/cc5/` | Clean-base route, Character Creator side: unattended CC5 runner, morph import, materials, export. Commands in its `README.md`. |
| `scripts/fix_rig_materials.py` | Image-to-3D route: restores a rigged GLB's normal and metallic-roughness maps from the GLB it was rigged from. |
| `scripts/export_fbx.py` | Image-to-3D route, inside Blender: an engine-ready FBX from a rigged GLB. |

Generation and measuring run on the `character-measurement` skill's scripts
(`tripo.py`, `gate.py`, `clean.py`, `sweep.py`, `face_screen.py`, `check.py`,
`patch.py`, `fit.py`): see [references/tools.md](references/tools.md).
