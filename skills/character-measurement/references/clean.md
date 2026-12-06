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
                        [--design 'NAME=REGION[,REGION...]' ...] [--base BASE]
uv run scripts/clean.py selftest [--out DIR]
```

A full run takes 2-3 minutes (`--fast`: under a minute; 5 shots, no sweep, no
persistence renders); a CC5 body at subdivision level 2 (285k vertices) took about
4 minutes. Blender renders the studio look in parallel with the render-free checks.
Write the front axis with `=`. Tripo API exports face `+X`.

MESH may also be an FBX, OBJ or .blend: `model_to_glb.py` first writes it as a
static GLB in its rest pose (armatures at rest, shape keys at zero) into DIR, and
every check runs on that file. Such a file stores no glTF alpha mode (Blender's
importer picks one), so `card_alpha` is `REPORT` there with a note: set and check the
card materials in the engine.

`--design` declares a feature the reference art really shows and the regions it
covers, for example `--design 'body hair=torso front,hips front,arm,leg front'` or
`--design 'face markings=head front'`. See [Design features](#design-features).

`--base` names the untouched base a CC5 character was morphed from, exported the same
way as MESH (same subdivision level, same export step, bind pose). Skin pressed into skin
that the base already has is then base design (`REPORT`); only the self-intersections the
build adds can `FAIL`, and only when they are deeper than pressed contact. See
[Base design](#base-design---base) and [Contact depth](#contact-depth).

## Outputs

```
DIR/clean.json        every check: value, unit, rule, verdict, evidence, finding ids;
                      every finding located in rig coordinates
DIR/review.md         the checks table, the findings list (at most 8 per view), the
                      design, contact and base-design sections and the reviewer rubric:
                      hand this to the reviewer agent
DIR/contact_sheet.png every shot (studio), findings circled (red FAIL, orange review)
DIR/findings/<id>.png studio | flat | clay crops of one finding, the finding circled
DIR/overlays/<shot>_detectors.png  flat look at half resolution: cyan spurious edges,
                      magenta foreign colour, yellow streaks, red back faces, green
                      face features
DIR/renders/          <shot>_studio|flat|clay.png, shots.json (the locked cameras),
                      studio.json (exposure, Blender), blender_studio.log
DIR/base_<stem>_rest.glb  with --base and a non-GLB base: the base as checked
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
findings, see below), `prev` (with `--prev`), `base_design` (with `--base`: a contact
the base already has), `contact` (surfaces pressed together). Self-intersection findings
give `value` in unique piercing edges, `points` in piercing points (each edge is cast both
ways), and the cluster's penetration depth: `depth_mm` (p95), `depth_max_mm`,
`depth_from`, `depth_samples`, `depth_bounded` and `rim_depth_mm` (see
[Contact depth](#contact-depth)).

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

Hair and lash cards (`card` class) and eye overlays (`overlay` class) are left out of
flat and clay, so the skin under them is judged; they stay in studio.

## Masks

- **Material classes** come from material names: `overlay` (occlusion, tearline: the
  thin alpha-blended overlays of a CC eye system, the wet lid margin and the soft
  corner shadow), `eye` (`Std_Eye_*`, `Std_Cornea_*`), `skin` (`Std_Skin_*`), `mouth`
  (teeth, tongue), `nail`, `card` (lash, brow, hair, opacity), else `surface`. Closed
  material: skin. Overlays are never part of the closed surface, are transparent to
  every look but studio and to every line-of-sight test, and are alpha-blended by
  design (no `card_alpha` rule).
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
| `holes` | 0 open boundary loops and 0 non-manifold edges on the closed material. `NEEDS_REVIEW` instead: a loop with a surface facing out within half its diameter behind it (an opening sealed by design); a loop no outside viewpoint sees into, i.e. 0 of 7000 rays (1000 directions over the whole sphere, at its centre and six points 40% of the way to its rim) reach it without first meeting an opaque surface (an opening hidden by design, such as CC5's tear ducts tucked behind the eyeball) | topology; a hole shows the inside, and one no viewpoint reaches shows nothing at rest (the reviewer checks animated expressions) |
| `cracks` | 0 boundary vertex pairs from different loops of the closed material closer than 2 mm | a weld that opened (material border, island split) |
| `faceting` | <= 5% of closed-surface edge length with a sagitta over 1 px. An edge of length L turning by angle t deviates from its arc by L*t/8 | a polygonal silhouette is visible past 1 px; 5% is the default tolerance |
| `normals` | <= 1% of stored normals on smooth surface (all edges at the vertex under 20 deg) deviate > 10 deg from the area-weighted geometric normal; none flipped (> 90 deg) | stale normals shade the old shape |
| `self_intersections` | 0 closed-surface edges piercing a non-adjacent triangle of the same surface (skin x skin, or the whole single material), in clusters (5 mm) that a locked close-up sees: the first opaque surface along the camera ray to an intersection point lies within 0.5 mm of it. Clusters no close-up sees (inside a crease, between touching toes, lips meeting inside the closed mouth) are `REPORT`. A seen cluster whose penetration depth (p95) is at most `contact_depth_mm` (1.0) is contact (`REPORT`, its own `piercing_contact` findings); a deeper one pokes through and FAILs. See [Contact depth](#contact-depth). With `--base`, a piercing whose edge ends and pierced-face corners all lie within 4 edge rings of vertices that pierce in the untouched base is base design (`REPORT`, its own `piercing_base_design` findings); the rest is judged as above. Every welded edge is cast as a segment both ways; a hit counts only if it crosses the face at an angle and lands on it | interpenetration a viewer can see (fused fingers, lips through lips); an intersection point lies on both surfaces, so a visible one is where the camera ray stops. Surfaces pressed less than 1 mm into each other read as one crease at the inspect scale (user tolerance, 2026-10-26). Contact the base already has in its bind pose is the base's design (user decision, 2026-10-26); what the build adds is not |
| `slivers` | report only: faces with a minimum angle under 2 deg | they shade badly only where normals disagree |
| `folds` | `NEEDS_REVIEW`: edges whose faces turn more than 150 deg | crumples; deep creases are legitimate |
| `backfaces` (screen) | no back face of the closed surface visible from outside in any shot; the finding sits where the line of sight enters | a hole, a fold or flipped faces, as the viewer sees it |
| `camera_alignment` | studio silhouette IoU >= 0.97 with the ray-cast silhouette in every shot, same rig box | setup |

### Contact depth

Closed lips, touching toes and the crease between the glutes or inner thighs press skin into
skin. That leaves the same visible intersection curve as geometry poking through other
geometry, so visibility cannot tell the two apart. Depth can. The user decided (2026-10-26):
pressed contact under about 1 mm deep is recorded for review (`REPORT`), and deeper
poke-through fails. This rule sits on top of the other two: only clusters a close-up sees
can `FAIL`, and with `--base` the contacts the base already has stay base design.

- **The lens.** Inside an intersection curve, each surface runs through the other's volume.
  Together the two surfaces wall a lens where the volumes overlap. A vertex on a wall is
  buried.
- **Buried vertices.** The inner end of each piercing edge (the end behind the pierced
  face) is buried. From the inner ends, a flood runs over the closed surface. It never
  crosses a piercing edge, so the intersection curve bounds it. It keeps a vertex when the
  closed surface's winding number 0.01 mm outside the vertex is 1 or more. Rays to infinity
  in 13 fixed directions count the surfaces they leave minus the surfaces they enter, and
  the median decides, so a ray that escapes through a hole (an eye opening) does not. The
  flood stops 60 mm from the nearest piercing point.
- **Depth of a vertex**: its distance to the other surface. 26 rays leave the vertex, 13
  within 45 degrees of its inward normal (across the lens to the other wall) and 13 within
  45 degrees of its outward normal (where the other volume ends just outside the vertex).
  The depth is the nearest first hit that leaves a volume through a back face. Hits on the
  vertex's own faces are skipped, and a first hit that enters a volume does not count.
  The intersection curve lies on the other surface too, so the depth is at most the
  distance to the nearest curve point of the vertex's wall. This bound catches a ray that
  misses the other wall. `depth_bounded` counts the samples it set.
- **Depth of a cluster**: the p95 of the depths of its buried vertices (the walls its inner
  ends lie on), plus the max. The p95 decides. The max is recorded and shown in
  `review.md`, so a reviewer sees a deep spike inside a shallow contact. When no buried
  vertex was measured (a contact under 0.01 mm, or one next to a hole), the cluster falls
  back to its rim depth (`depth_from: rim`): how far its inner ends lie behind the planes
  of the faces they pierce.
- **Validation.** On a CC5 bodybuilder (2026-10-26), the p95 of every lens with two separate
  walls agreed within 0.3 mm with the closest-point distance from each wall to the other
  (no rays). The lips and the glute cleft each form one wall, joined where their curves
  end. Split by normal direction into their two sides, they agreed within 0.1 mm.
- **Why not the edge alone.** An inner end sits next to the curve, so it shows only the rim
  of the lens, never its middle. Across a wall standing on the skin it measures how far the
  edge runs past the wall, not how deep the wall sinks: on the self-test's 0.5 mm contact
  the rim read 0.74 mm and the lens 0.50 mm. `rim_depth_mm` ([p95, max]) records it.
- **Tolerance.** `contact_depth_mm` (1.0) is a user tolerance: at the inspect scale
  (4.4 px/mm), surfaces within 1 mm of each other read as one crease. A `--rules` override
  is a user decision and is recorded.
- **Outputs.** Contact findings (`piercing_contact`, `contact: true`, severity 1) get crops
  and their own section in `review.md`, sorted by depth and outside the per-view cap.
  `checks.self_intersections` adds `fail_clusters`, `contact_clusters`, `fail_edges`,
  `contact_edges`, `contact_depth_mm` and `depth` (buried, measured and curve-bound
  vertices, walls, flood rounds, seconds, method); `visible_clusters` counts both kinds.
  With `--prev`, an earlier `FAIL` that is now contact is listed as `reclassified`, not as
  `removed`.

### Base design (`--base`)

A CC5 character is a morph of a base whose bind pose already presses skin into skin.
Neutral_M at subdivision level 2 does so at the inner eye corners and the mouth
corners. The user decided (2026-10-26) that those contacts are design. The check
therefore fails only the intersections the build adds. Every other check, and the
visibility and contact rules for new intersections, stay as they are.

- **The base.** BASE is the untouched base template the character was morphed from
  (for example `Neutral_M.ccAvatar` from CC5's templates). Do not use a fitted base
  (`fit_body`'s output), because its body sliders already carry the build. Export it
  the same way as MESH: the same export step, the same subdivision level and options,
  bind pose. Export it once per base and subdivision level and keep it in the run
  folder. The CC5 tools' README (`character-builder/scripts/cc5/README.md`) has the
  command. FBX, OBJ and .blend bases are converted like MESH (`DIR/base_<stem>_rest.glb`).
- **Matching.** A morph keeps the topology, so rows correspond by index within each
  mesh of the same name (CC_Base_Body, ...). A mesh is matched only when each of its
  primitives has the same material, row count and face count, and at least 99.9% of
  rows carry the base's UV. A morph does not move UVs, so a reordering or an offset
  shows up in this test. Triangle agreement is recorded too. Blender splits a few
  concave quads on the other diagonal, which leaves the rows as they are. Meshes
  without closed surface are skipped (Neutral_M's `Boxers`).
- **The rule.** Base contact vertices are the welded vertices of every piercing in the
  base: the edge's two ends and the pierced face's three corners. They are mapped into
  MESH and grown by `base_rings` (4) edge rings over its closed surface. A piercing of
  MESH is base design when all five of its vertices lie in that neighbourhood. Both
  sides of the contact must match, so a new poke-through next to an old contact stays new.
  Base-design points and new points are clustered (5 mm) separately. A contact that
  grows past the neighbourhood therefore keeps its new part as a new cluster.
- **Why 4 rings.** A CC5 morph moves the level-0 cage. Each subdivision level halves
  the edges, so at level 2 (the face-rig default) one cage edge is 4 edge rings. A
  contact that moves by less than one cage edge is the same contact. The ring count
  follows the mesh, not a millimetre value. On a bodybuilder's level-2 skin the median
  edge was 1.2 mm on the head, 2.4 mm on the arms, 4.5 mm on the legs and 5.6 mm on the
  torso. Around Neutral_M's contacts (all on the face) the 4-ring neighbourhood reached
  0.5 mm p50, 2.3 mm p95 and 9.4 mm at most from the nearest base contact vertex. Use
  `--rules` with `{"base_rings": 2}` at level 1 and 1 at level 0. A rule override is a
  user decision and is recorded.
- **No silent pass.** When a mesh has no counterpart in BASE, has different vertex or
  face counts, or its rows do not correspond, clean.json records the reason
  (`checks.self_intersections.base.meshes`, `unmatched_meshes`, `fallback`, and the
  check's `note`). Piercings on that mesh are judged by the rule without a base:
  visible `FAIL`, hidden `REPORT`.
- **Outputs.** `checks.self_intersections` adds `base_design_edges`, `new_edges`,
  `base_design_clusters` and `unmatched_points`, plus `base`: the base's own piercing
  count, its contact vertices and the per-mesh match. Base-design findings
  (`piercing_base_design`, `base_design: true`, severity 0) get crops and their own
  section in `review.md`. They are not part of the per-view cap. With `--prev`, an
  earlier `FAIL` that is now base design is listed as `reclassified`, not as `removed`.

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

### Design features

Features the reference art really shows, such as painted body hair or face
markings, trip the texture detectors by construction. Declare each one with
`--design 'NAME=REGION[,REGION...]'`; a region is a few words that must all appear in
a finding's region name (`torso front` matches `torso, left front`; `arm` matches
`left arm`; region names come from the rig: head, neck, torso, hips, arm, hand, leg,
foot, with left/right/centre and front/back). Spurious edges, foreign colour and
streaks there, dense fields included, become one `REPORT` finding per feature and
region under the `design_features` check, listed in their own section of `review.md`
and never gating. Holes, cracks, seams, blobs, folds, self-intersections and every
other check are untouched, as are texture findings outside the declared regions.
Declare only what the art shows; a bearded test character used `body hair=torso front,hips front,arm,leg
front`, which grouped 729 findings into 7 regions.

### Materials

| Check | Rule | Basis |
|---|---|---|
| `metallic` | metallic <= 0.1 on >= 99% of every dielectric material's area (factor x ORM blue) | skin, eyes, cloth and hair are not metals |
| `skin_roughness` | skin roughness median within 0.3-0.8 | PBR range for skin |
| `albedo_range` | <= 5% of skin texels with max channel outside 30-240 sRGB | PBR albedo range |
| `cornea` | corneas transparent, or roughness <= 0.2 | an opaque rough cornea has no catchlight: a painted-on eye |
| `card_alpha` | hair and lash cards use alphaMode MASK or dithering, not BLEND; `REPORT` with a note when the model came from FBX, OBJ or .blend, which store no glTF alpha mode (Blender's importer makes CC5's lashes BLEND) | BLEND sorts per object and flickers in-engine; an importer default says nothing about the engine's material |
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
- **Design features**: findings under `design_features` lie where the art shows a
  declared feature. Judge each group once, on whether the feature reads as in the art
  (placement, density, colour); raise it only if it looks wrong for that feature.
  Design never covers holes, cracks, seams, blobs or a feature the reference does not
  show.
- **Cap and merge**: at most 8 findings per view; within 5 mm is one finding.
- **Refute**: a second agent tries to refute every finding that stands, from the
  same evidence. Keep only what survives, with the refutation attempt recorded.

## Self-test

`clean.py selftest` builds a capsule normalised to the rig (radius 50 mm, ~1 mm
edges and ~5-6 texels/mm in a 300 mm band) with a tileable skin texture, injects
holes, a ring cut (crack), a blob, a half-sunk 6 mm cube (a 3 mm poke-through seen by
its close-up: must be `FAIL`), a 6 mm cube sunk 0.5 mm (pressed contact seen from 35
degrees above: must be contact, `REPORT`), two interpenetrating cubes 45 mm inside the
body (seen by no camera: must be `REPORT`), a delta-E 8 UV seam step, a 1 mm dark
streak, a 10 L* directional bake and (separately) quality-8 JPEG blocking, and scores
recall and false positives per detector on the defects mesh and a clean twin, for a
named skin material and a single unnamed material. Both visible cubes must also measure
within half of their injected depth (they read 2.9 and 0.5 mm). It then runs the whole
pipeline once without Blender, where the contact cube must be listed under `## Contact`
in `review.md`. It passes only with full recall and no false positives. Run it after
changing any detector.

The base-relative case (`--base`) builds three files with one capsule. The base has a
built-in contact: a 6 mm skin cube half sunk into the front of the body, plus a second
cube 2 mm off the skin. The morph has the same topology. It slides the first cube 1.5 mm
along the skin, which moves its contact by one or two edge rings. It pushes the second
cube halfway into the body. The third file is the base with one more cube, so its
vertex counts differ. The close-ups look from 35 degrees above, because a view
straight down a cube's normal hides its contact behind the cube's outer face. The
case must give these results:
- The kept contact is `piercing_base_design` (`REPORT`).
- The new poke-through is `FAIL`.
- Without the base, both are `FAIL`.
- With 0 rings, part of the moved contact is new, which shows that the neighbourhood is
  needed.
- Against the third file, the mismatch is recorded and both are `FAIL`.

A second pipeline run with `--base` must list the kept contact under `## Base design`
in `review.md`.

## Known limits

- The skin colour mask of single-material meshes misses skin far from the face
  colour (tattoos, strong baked shadow) and admits skin-coloured cloth.
- `foreign_colour` and `thin_streaks` cannot tell paint from defects; they need
  review by design. Body hair and dense painted detail collapse into `dense`
  findings.
- Self-intersections between coplanar overlapping faces are not found (no edge
  crosses a face).
- Which contacts the base has depends on the subdivision level. Neutral_M's bind OBJ
  (level 0) had 624 piercing edges at the lips, the inner eye corners and the toes. Its
  level-2 Unity FBX has 508, in 4 clusters: the inner eye corners and the mouth corners.
  The rest of the lip line, the toes and the thighs do not cross at level 2. On a
  bodybuilder built from it, `--base` made the eye and mouth corners base design (563
  edges). Of the 21 visible new clusters, 6 toe clusters were contact (0.5-1.0 mm p95).
  The lip line (1.4 mm), the big toes (1.6 mm), the glute cleft (2.4 mm) and the inner
  thighs (20 mm) still `FAIL`.
- Depth: the p95 can hide a small deep spike inside a wide shallow contact, so
  `review.md` shows the max beside it. A grazing contact whose curve is only partly found
  (an edge crossing a face at under 0.06 degrees is not detected) can leave buried
  vertices whose rays meet no wall. Their depth is then the distance to the nearest
  found curve point, an upper bound that can reach several millimetres. This error only
  raises the depth, toward `FAIL`, and `depth_bounded` counts such samples. On the
  bodybuilder, a hidden 12-vertex contact in the crotch read 5.8 mm p95 this way, while
  its two sides lay at most 0.7 mm apart.
- The studio look shows hair cards and alpha; flat and clay do not. CC5's eye
  overlays render with Blender's alpha, not CC5's eye shaders: expect faint light arcs
  above the eyes in the studio crops.
- Faceting is judged on the mesh as exported: a CC base meant to be subdivided in
  the engine fails at level 0; run clean.py on the subdivided mesh.
