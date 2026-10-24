# Clean at close range

`scripts/clean.py` answers one question about a character the user will look at up
close all day: **is it free of the defects a viewer sees at that range?** It does
not judge likeness (the gates do). It judges holes, cracks, facets, stale normals,
interpenetration, blobs, seams, padding bleed, baked lighting, JPEG blocking, texel
density, PBR mistakes, and texture defects that only show on the surface.

Run it on a raw generator mesh, after every cleanup or texture pass, and before
handing a character to the user:

```
uv run scripts/clean.py run MESH.glb --out DIR [--front-axis=+X] [--ref ART.png]
                        [--prev PREV_DIR] [--display inspect|desk] [--fast]
uv run scripts/clean.py selftest [--out DIR]
```

A full run takes 2-3 minutes (`--fast`: under a minute; 5 shots, no sweep, no
persistence renders). Blender renders the studio look in parallel with the
render-free checks. Write the front axis with `=`. Tripo API exports face `+X`.

MESH may also be an FBX, OBJ or .blend: `model_to_glb.py` first writes it as a
static GLB in its rest pose (armatures at rest, shape keys at zero) into DIR, and
every check runs on that file. An FBX carries no glTF alpha mode, so `card_alpha`
on a converted FBX reports Blender's import choice, not what the engine will do.

## Outputs

```
DIR/clean.json        every check: value, unit, rule, verdict, evidence, finding ids;
                      every finding located in rig coordinates
DIR/review.md         the checks table, the findings list (at most 8 per view) and the
                      reviewer rubric: hand this to the reviewer agent
DIR/contact_sheet.png every shot (studio), findings circled (red FAIL, orange review)
DIR/findings/<id>.png studio | flat | clay crops of one finding, the finding circled
DIR/overlays/<shot>_detectors.png  flat look at half resolution: cyan spurious edges,
                      magenta foreign colour, yellow streaks, red back faces, green
                      face features
DIR/renders/          <shot>_studio|flat|clay.png, shots.json (the locked cameras),
                      studio.json (exposure, Blender), blender_studio.log
```

stdout carries one JSON summary: verdict, failing and review checks, finding counts,
seconds.

## Verdicts

| Verdict | Meaning |
|---|---|
| `FAIL` | Breaks an absolute rule at the stated display scale. Fix it. |
| `NEEDS_REVIEW` | A candidate the tool cannot settle: paint or defect, an opening by design or a hole. A reviewer decides with the rubric below. |
| `REPORT` | Measured, never gating (no physical line, or the mask it needs was unavailable). |
| `PASS` | Within the rule. |
| `SETUP_ERROR` | The studio renders and the ray-cast looks disagree (IoU < 0.97 or a different rig box). Fix the setup before reading crops. |
| `NOT_RUN` | Input missing (for example no Blender, so no studio look). |

The run's verdict is `SETUP_ERROR` if any check has it, else `FAIL` if any check
fails, else `NEEDS_REVIEW` if any check needs review, else `PASS`. `REPORT` and
`NOT_RUN` never gate.

## Finding fields

`id`, `check`, `detector`, `verdict`, `severity` (provisional 1-3; the reviewer
re-rates 0-4), `rig` (metres on the 1.75 m rig: x to the character's left, y to
the back, z up), `region`, `value` and `unit`, `size_mm`, `view` (the shot that
sees it best) and `views` (all shots that found it), `px` and `crop`,
`persists_20deg` (re-detected at +-20 degrees), `mirrored` (a finding of the same
detector within 8 mm of the mirrored position; `null` on the midline),
`in_face_feature` (share inside eyes, brows or lips), `colour_vs_ref_dE` (with
`--ref`: distance from the nearest reference colour), `dense` (a cluster of short
findings, see below), `prev` (with `--prev`).

## Display scales

A defect matters if it is visible at the app's range. Two scales, both user
tolerances, never fitted to a mesh:

| `--display` | Screen px per character mm | Meaning |
|---|---|---|
| `inspect` (default) | 4.4 | The head, crown to chin (~0.23 m on the 1.75 m rig), fills ~1000 px |
| `desk` | 0.5 | The whole 1.75 m body is ~900 px tall |

Close-ups render at 6 px/mm, finer than either display, so a detector resolves what
the display could show; sizes are converted back to the display scale where a rule
says "px". Padding (mip bleed) is always judged at the desk scale, the coarsest mip
any view samples.

## Looks

Every shot has three looks through one camera matrix, so a pixel is the same
surface point in all three:

- **studio** (Blender, Cycles, render_character's import, normalisation, Standard
  colour management and key/fill/rim rig): exposure is set so an 18% grey Lambert
  sphere lit by the rig peaks at middle grey (L* 50). The gate's exposure-0 rig
  overexposes close-ups by about two stops; at grey-card exposure a clipped skin
  pixel means a glossy material.
- **flat** (ray cast, Open3D): unlit base colour, sampled from the image that
  feeds `baseColorTexture` (times `baseColorFactor`), 2x2 supersampled. Not the
  first image node: PBR exports carry ORM and normal images too.
- **clay** (ray cast): grey Lambert from the stored vertex normals, back faces
  red (a hole or fold seen from this camera).

Hair and lash cards (`card` class) are left out of flat and clay, so the skin under
them is judged; they stay in studio.

## Masks

- **Material classes** come from material names: `skin` (`Std_Skin_*`), `eye`
  (`Std_Eye_*`, `Std_Cornea_*`), `mouth` (teeth, tongue), `nail`, `card` (lash,
  brow, hair, opacity, occlusion, tearline), else `surface`. Closed material: skin.
- **Single-material meshes** (raw Tripo): the whole mesh is the closed material,
  and skin is colour: within delta-E 20 of the face-centre skin colour (L* weighted
  0.5, so shading and baked occlusion move it less than hue), closed over 2 mm so
  painted lines inside skin count as skin.
- **Face features** (eyes +2.5 mm, brows +2 mm, lips +1.5 mm) come from MediaPipe
  face landmarks on the front and quarter head shots, kept as rig points so every
  other view masks them by position. Without them, foreign colour and streaks on
  head shots are `REPORT`.

## Rules

Units: millimetres on the 1.75 m rig, px at the display scale, CIE76 delta-E (2.3
noticeable, 5 clear, 10 obvious), L*. Override any value with
`--rules RULES.json` (`{"set_by": "who", "seam_de": 4.0, ...}`): an override is a
user decision and is recorded.

### Hard geometry

| Check | Rule | Basis |
|---|---|---|
| `holes` | 0 open boundary loops and 0 non-manifold edges on the closed material. A loop with a surface facing out within half its diameter behind it is `NEEDS_REVIEW` (an opening sealed by design, such as a tear-duct shell) | topology; a hole shows the inside |
| `cracks` | 0 boundary vertex pairs from different loops of the closed material closer than 2 mm | a weld that opened (material border, island split) |
| `faceting` | <= 5% of closed-surface edge length with a sagitta over 1 px. An edge of length L turning by angle t deviates from its arc by L*t/8 | a polygonal silhouette is visible past 1 px; 5% is the default tolerance |
| `normals` | <= 1% of stored normals on smooth surface (all edges at the vertex under 20 deg) deviate > 10 deg from the area-weighted geometric normal; none flipped (> 90 deg) | stale normals shade the old shape |
| `self_intersections` | 0 closed-surface edges piercing a non-adjacent triangle of the same surface (skin x skin, or the whole single material). Every welded edge is cast as a segment both ways; a hit counts only if it crosses the face at an angle and lands on it | interpenetration (fused fingers, lips through lips) |
| `slivers` | report only: faces with a minimum angle under 2 deg | they shade badly only where normals disagree |
| `folds` | `NEEDS_REVIEW`: edges whose faces turn more than 150 deg | crumples; deep creases are legitimate |
| `backfaces` (screen) | no back face of the closed surface visible from outside in any shot; the finding sits where the line of sight enters | a hole, a fold or flipped faces, as the viewer sees it |
| `camera_alignment` | studio silhouette IoU >= 0.97 with the ray-cast silhouette in every shot, same rig box | setup |

### Soft geometry

| Check | Rule | Basis |
|---|---|---|
| `blobs` | `NEEDS_REVIEW` when a skin patch has Gaussian curvature above 1/(7 mm)^2 (angle deficit; sqrt(K) is 1/radius), is compact (s1/s2 <= 2.2) and small (<= 16 mm), stands >= 0.3 mm above a 2-ring of coherent normals (>= 0.8, so not a fingertip or nose tip), and has no mirror twin within 8 mm (bilateral anatomy comes in pairs; a midline bump has no twin and stays) | droplet bumps from generation; top 12 by height are listed |

### Texture

| Check | Rule | Basis |
|---|---|---|
| `uv_seams` | a run of same-class seam (UV seam or tile border) whose step exceeds 3x the texture's local L* spread FAILs with more than 10 px (at the display scale) of it above delta-E 5, and needs review above delta-E 2.3. Sides are 3x3 texel patches 1-4 texels inside each face, at three points along each edge (median) | clear and noticeable steps; contrast masking (busy texture hides a step); single-material meshes judge only seams with skin colour on both sides |
| `mip_bleed` | island-border mip texels at the desk view's level within delta-E 5 (p95) of the island-only average | padding wide enough that far views do not pull gutter colour across seams |
| `baked_lighting` | per skin face, L* = a + b.n + c.(ao - mean): FAIL when the swing with surface direction 2\|b\| > 5 L* or the step from open skin to a half-occluded crease c/2 > 5 L*; REPORT above 2.3. Area-weighted, two passes with 3-MAD outliers dropped, cards excluded from the occluders, faces whose rays meet back faces (buried) dropped | albedo must not depend on light direction or occlusion |
| `jpeg_blocking` | visible 8x8 block edges (>= 2.3 L* step on the grid with neighbouring steps < 1 L*) on <= 2% more smooth block borders than mid-block, unless 8 texels span under 2 px at the display scale | noticeable steps in smooth skin; blocks too small to see do not count |
| `texel_density` | median skin texels/mm >= display px/mm; FAIL at >= 1.5x magnification (half an octave), REPORT between | a magnified texture softens |
| `effective_resolution` | report only: the largest down-and-up resample factor (of 1.5-8) that restores the texture within 1 L* (p95); effective density = nominal / factor | projected or upscaled content carries less detail than its pixel count |
| `spurious_edges` (screen) | no colour edge (delta-E >= 5 across 2 px at 6 px/mm) with no geometry edge under it (stored normals turning >= 15 deg across 2 px, a depth step >= 1.5 mm, a part border or the silhouette, dilated 2 px), skin on both sides (0.5 mm), longer than 5 mm outside face features: FAIL. Shorter, inside eyes/brows/lips, or seen only in the coarse sweep: `NEEDS_REVIEW` | an edge the geometry does not explain is painted: projected jewellery, hairlines, painted finger gaps, seams |
| `foreign_colour` (screen) | `NEEDS_REVIEW`: skin patches >= 2 mm^2 more than delta-E 10 from the skin around them (15 mm window), outside face features | paint, makeup or a projection error |
| `thin_streaks` (screen) | `NEEDS_REVIEW`: streaks under 2 mm wide and >= 4 mm long, >= 6 L* darker (black top-hat) or brighter (white top-hat) than the closing at 0.5-1.5 mm, outside face features | tear streaks, liner smears, torn-paper ridges |
| `inner_parts` (screen) | `NEEDS_REVIEW`: teeth or tongue visible over >= 2 mm^2 | an open mouth by design, or lips that do not close |

Dense screen findings: in one view, six or more short findings (< 15 mm) of one
detector whose masks touch after a 3 mm dilation become one `dense` field finding
(`NEEDS_REVIEW`): body hair, pores and painted stipple look like this; a single
defect rarely does. Findings of 15 mm or more keep their own identity.

Close-up shots judge what they see. The coarse sweep (8 azimuths of the whole body
at 2 px/mm) only reports large findings (3x the length, 4x the area) on surface no
close-up sees.

### Materials

| Check | Rule | Basis |
|---|---|---|
| `metallic` | metallic <= 0.1 on >= 99% of every dielectric material's area (factor x ORM blue) | skin, eyes, cloth and hair are not metals |
| `skin_roughness` | skin roughness median within 0.3-0.8 | PBR range for skin |
| `albedo_range` | <= 5% of skin texels with max channel outside 30-240 sRGB | PBR albedo range |
| `cornea` | corneas transparent, or roughness <= 0.2 | an opaque rough cornea has no catchlight: a painted-on eye |
| `card_alpha` | hair and lash cards use alphaMode MASK or dithering, not BLEND | BLEND sorts per object and flickers in-engine |
| `gloss` (studio) | <= 1% of visible skin clips (sRGB >= 250) at grey-card exposure in the head and hand shots | clipping at correct exposure is a glossy material |

## Persistence and `--prev`

Up to 40 screen findings from close-ups are re-detected in small windows rendered
at +-20 degrees about the finding point. A finding that does not persist in both
loses `FAIL` (becomes `NEEDS_REVIEW`) and says so.

`--prev PREV_DIR` reuses that run's cameras (`renders/shots.json`), so the same
shots compare. Findings match by detector and position within 5 mm:
`prev.removed`, `prev.persisting`, `prev.new`, plus every check whose verdict
changed. After a fix pass, the targeted findings should be removed and nothing new
should appear outside the fixed region.

Each run normalises its own mesh by its bounding box, so an edit that moves the feet
or hands shifts the whole rig frame: on one character a 1 cm shift turned every
finding into "removed" plus "new". clean.json therefore records the run's `frame`,
and `--prev` maps the previous cameras and finding positions through the mesh's world
when both meshes share one (same front axis, scale within 5 %, offset under 10 cm);
`prev.frame_anchor` says which happened. A previous run without `frame` (older
clean.py) still matches in rig frames: re-run it first.

## Reviewer rubric

`review.md` repeats this for the reviewer agent.

- **Severity 0-4.** 0 not a defect; 1 visible only when searched for; 2 visible at
  the stated scale; 3 obvious at that scale; 4 breaks the character.
- **A claim stands only if it**
  1. names its layer through the triple: flat only = texture; clay only =
     geometry; studio only = material or lighting;
  2. persists over +-20 degrees;
  3. is not mirrored (a soft finding with a mirrored twin is usually deliberate
     anatomy or paint; mirroring never excuses a hole, seam or crack);
  4. is visible at the stated display scale, not only in a 6 px/mm crop;
  5. has its colours checked against the reference art (`--ref`): a colour that is
     in the reference may be intended, so judge its placement.
- **Cap and merge**: at most 8 findings per view; within 5 mm is one finding.
- **Refute**: a second agent tries to refute every finding that stands, from the
  same evidence. Keep only what survives, with the refutation attempt recorded.

## Self-test

`clean.py selftest` builds a capsule normalised to the rig (radius 50 mm, ~1 mm
edges and ~5-6 texels/mm in a 300 mm band) with a tileable skin texture, injects
holes, a ring cut (crack), a blob, a half-sunk cube (piercing), a delta-E 8 UV seam
step, a 1 mm dark streak, a 10 L* directional bake and (separately) quality-8 JPEG
blocking, and scores recall and false positives per detector on the defects mesh
and a clean twin, for a named skin material and a single unnamed material, then runs
the whole pipeline once without Blender. It passes only with full recall and no
false positives. Run it after changing any detector.

## Known limits

- The skin colour mask of single-material meshes misses skin far from the face
  colour (tattoos, strong baked shadow) and admits skin-coloured cloth.
- `foreign_colour` and `thin_streaks` cannot tell paint from defects; they need
  review by design. Body hair and dense painted detail collapse into `dense`
  findings.
- Self-intersections between coplanar overlapping faces are not found (no edge
  crosses a face).
- The studio look shows hair cards and alpha; flat and clay do not.
- Faceting is judged on the mesh as exported: a CC base meant to be subdivided in
  the engine fails at level 0; run clean.py on the subdivided mesh.
