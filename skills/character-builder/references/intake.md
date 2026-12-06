# Intake: the brief

Every build starts from one `brief.yaml` in its run folder. Fill each field from
the first source that has it:

1. the goal text the user gave;
2. an existing brief for this character (the project's defaults file says where
   briefs live);
3. the project's character defaults (its `AGENTS.md` names the file);
4. the defaults below.

Anything taken from 3 or 4 goes into the `defaulted` list with its source.
Never stop to ask; the user reviews `defaulted` in the final report.

Ask only when the user is present and starts the build interactively. Then put
all questions in one message, with the default as the recommended answer:
which reference governs the face, the deliverable, a naked or as-drawn base, and
the budget.

The skill's own defaults assume a character seen up close (`face-rig`, judged at
`inspect` scale). When the project names no rig-ready base tool, fall back to
`rigged-animated` and say so in `defaulted`.

## Template

```yaml
character: <name>                 # from the goal; file names use it in lower case
run: <name>-<YYYYMMDD-HHMM>       # one folder per run under the project's build root
references:
  full_body_front: <path>         # required: from the goal
  others: []                      # optional: head sheet, sides, back, expressions;
                                  # each one adds gates (see character-measurement)
  governs_face: full_body_front   # which reference wins when they disagree
deliverable:
  kind: face-rig                  # face-rig (clean base) | rigged-animated | likeness-only
  rig_base: auto                  # face-rig: a base character file, or auto (neutral
                                  # female/male by the art; toon base for cartoon proportions)
  animations: [preset:idle]       # rigged-animated: Tripo presets; face-rig: clip files
                                  # for the base's skeleton (the project's defaults name them)
  base: as-drawn                  # as-drawn | naked (a clothing layer comes later)
  formats: [fbx, glb]
  subdivision: 2                  # face-rig export level: 2 stays smooth in close-ups,
                                  # 1 is lighter but shows corners at inspect scale
  skeleton: unity                 # the engine convention: unity | mixamo | unreal | vrm
  poly_budget: none               # none keeps full detail; a number means decimate
acceptance:
  silhouette_iou: report          # a number only when the user has set one
  face_tier1: pass-if-calibrated  # otherwise report
  clean: pass                     # clean.py: no hard FAIL, no confirmed finding of severity >= 2
  display: inspect                # the viewing scale clean.py judges at: inspect | desk
  visual: verifier-agrees         # a fresh agent compares the final sheet with the art
budget:
  credits: 300
  hours: 8
plateau_rounds: 3                 # improvement rounds without a gain beyond noise
milestones: [generated, improved, rigged, final]
defaulted: []                     # field: source, for every value from steps 3-4
```

## Run folder

```
<build root>/<character>/<run>/
  brief.yaml
  status.md        # first line: WORKING | DONE | STOPPED | WAITING
  ledger.jsonl     # every paid call (tripo.py --ledger)
  gen/  wrap/  cc5/  rig/  work/
  sheets/          # one PNG per milestone (report.py)
  gates/           # or the gate config's evidence root: stage folders per milestone,
                   # each with the gate's summary.json and clean.py's clean/ folder
```

The build root comes from the project's defaults. Without one, use
`character-builds/` at the project root, and add it to `defaulted`.

## status.md

```
WORKING
# <character> — run <run>
Started 2026-01-01 10:00, budget 300 credits / 8 h. Spent: 60 credits, 0.6 h.
Route: face-rig through image-to-3D source, clean base wrap, CC5 morph and export.

## Defaulted
- base: as-drawn (skill default)

## Milestones
### generated (10:24)
...
```

Every milestone section says, in plain words: what changed, the scores against
their lines, what the sheet shows, and the next step.
