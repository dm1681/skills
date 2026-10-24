# Playbook

What has worked when building characters from reference art, and what has not.
Decide by situation: the deliverable, the art, the gap the gates and the sheet
show.

## Principles

- **The generator sets the likeness ceiling.** Spend effort on the input and the
  generator settings before any edit loop. In past builds, a day of edit loops
  moved a face score by about its own noise, while a better generation (finer
  geometry, or a head made from real head views) moved it ten times further.
- **Regenerate rather than polish** when the gap is large. Polish only what a new
  generation will not fix.
- **Generator habits survive input edits.** A feature the generator adds on its
  own (a pout, a scowl, fused hair) comes back after you edit the input image. Fix
  it in geometry or texture instead.
- **Seeds and sampler settings do not buy likeness.** Seed sweeps returned results
  within noise of each other.
- **Scores are coarse.** Large differences are real; changes inside the measured
  noise are not. Compare candidates in pairs with shared camera jitter
  (`face_screen.py`), and look at the sheet every time.
- **The gates do not see colour, gloss or local texture damage.** Wrong iris or
  hair colour, wet-looking skin, smears and painted seams pass every gate. A fresh
  agent comparing the milestone sheet with the reference catches them; do that at
  every milestone.

## Route by deliverable

| Deliverable | Route | Cost (Tripo, Oct 2026) | Notes |
|---|---|---|---|
| `likeness-only` | Image-to-3D from the full-body art: finest geometry (`--geometry-quality detailed`), detailed texture | 60 credits | Painted art transfers as painted texture, so it scores well against painted references |
| `rigged-animated` | The above, then auto-rig (`tripo.py rig-check`, `rig`) and animation presets (`retarget`) | about 35 more | Body skeleton only: no blendshapes, so no facial expressions |
| `face-rig` | A rig-ready parametric base (for example Character Creator) shaped onto the generated model, with the generated colours projected | — | Not automated by this skill. Use project tooling if the project's defaults name it; otherwise build `rigged-animated` and report `face-rig` as the next step |

**Style.** A parametric base made from sliders and photo tools looks generic next
to stylized or painted art. It is fine for realistic humans.

**Reference views.** A head sheet that agrees with the full-body art is the
biggest single likeness lever: generate the head from its views (multiview) and
graft it at the neck. When the two disagree, `governs_face` decides, and a graft
that worsens the governing reference's score is rejected.

**Moderation.** Image-to-3D services may refuse revealing art (Tripo code 2008;
nothing is charged). The refusal is not deterministic: resubmit the identical
request up to three times. After that, end `WAITING` with the exact step for the
user (for example, export from the service's web app). An existing, more covered
reference the user drew may be used if the brief lists it. Never edit the art.

## Fix by gap

| Gap (how it shows) | Fix | Check with |
|---|---|---|
| Outline or proportions off (silhouette overlay) | Fit the body to the outline (bone scales, or a region fit); regenerate if large | Silhouette gate |
| Face reads as someone else (`LOOKALIKE` or `FAIL` at full-body scale) | Landmark-guided deformation: move the eyes, nose, mouth and jaw toward the reference's landmarks; positions only | `face_screen.py`, then the gate |
| Head detail poor at close range, with agreeing head views | Multiview head, grafted at the neck | Both face tiers; reject a drop on the governing reference |
| Colour wrong: irises, hair, skin | Recolour in the texture, chroma only where possible | The sheet; `color.py` |
| Painted defects: smears, seams, smudges, halos | Projection-paint from the gate camera onto the texture, editing only the target's UV island | Regression gate with target masks |
| Holes, flaps, folds, shards, blobs | `patch.py`: rebuild a declared region, every byte outside identical | `check.py`; regression gate |
| Wet or plastic look | Roughness and specular, not base colour | Studio look against flat look |
| Fused fingers or limbs | Regenerate from a clearer pose before editing | Structural checklist |

Work the largest gap first. One idea per turn: write one parameterised edit and
sweep it (`sweep.py`), rather than one attempt per turn.

## Plateau and escalation

After `plateau_rounds` rounds (default 3) without a gain beyond noise, change
level instead of trying again:
1. regenerate with stronger settings or more views;
2. change the input: a cleaner pose, a higher-resolution crop, a view the user
   already made;
3. stop with `STOPPED`, delivering the best result and the reason.

## Never

- Sweep seeds or tune generator settings to chase a score.
- Alter reference art to get past moderation.
- Calibrate thresholds from the project's own 3D models or their renders.
- Edit thresholds, tolerances, calibration files or references to turn a verdict.
- Claim a milestone without its sheet.

## Measuring in an unattended run

- Write the gate config from the `character-measurement` example. Pass the
  front axis explicitly: Tripo API exports face +X; check any other file with a
  render before gating.
- Reuse an existing calibration only when it came from 2D art of a similar style
  at a similar face size. Otherwise the face gates stay `REPORT` and the visual
  check decides. Spend at most 30 minutes on calibration in an unattended run.
- Without calibration, acceptance means a gain over the first generation beyond
  noise, plus the visual check agreeing with the sheet.
