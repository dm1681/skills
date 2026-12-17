# Specification, metrics and the final protocol

## spec.json

```json
{
  "class": "hard",
  "size_m": {"x": [0.11, 0.13], "y": [0.08, 0.09], "z": 0.095},
  "closeup_px_per_mm": 4,
  "stands": true, "ground": true,
  "budget": {"triangles": 60000},
  "parts": {
    "cup":    {"touches": ["handle"]},
    "handle": {},
    "label":  {"objects": "label_*", "closed": false, "intersects": ["cup"]}
  },
  "allow": [{"check": "razor_edges", "part": "label", "why": "printed foil"}]
}
```

- A part is an object name, or a pattern in `objects`. All parts must exist.
  A pattern is one part: where each chair leg must touch the seat, list each leg.
- `touches`: must meet within `contact_mm` (where you give none: 0.5, or 0.1% of the
  smaller part if that is more) and may sink in `embed_mm`
  (5). `intersects`: may overlap at any depth; `garment` writes it for cloth and what lies
  under it, except for a pair you gave `touches`. Draped cloth hangs some millimetres off the
  skin: give a part that should touch it a `contact_mm` of its own. `floating`: really hovers.
- `closed: false` for sheets, cards and open shells. `deforms: true` for skin
  and cloth. `class: "organic"` relaxes the edge rules.
- `"ground": false` for a thing that rests on another (a cup on a saucer);
  `"stands": true` still checks its balance. Lint a prop on a table together
  with the table, so that its contact is measured. `"symmetric": "x"` warns of a part
  that should mirror and does not; `"self_intersects": true` allows one that folds.
- One number for an axis of `size_m` means +/-2%; `[low, high]` sets your own range.
- For the whole model: `contact_mm` (a part may have its own), `embed_mm` and `penetration_mm` (1: how far parts
  that should not meet may overlap). Per part, when meant: `"in_size": false` (left out of `size_m`: hair, a hat),
  `"hard": true` (razor edges count, in an organic model too), `loose_islands` (made of
  many pieces), `uniform_roughness` (one value), `uv_shared` (pieces share texels).
- `closeup_px_per_mm`: pixels per mm in the closest view it must survive. A
  face filling a 1080p frame is about 5, a chair across a room 0.5.

- The file is `<model>.spec.json` beside the model; `lint` reads what `--spec` names. `human create`
  writes one, for your own script's model you write it. Commands that make a new file from the
  model carry it along and keep what you wrote; where one reports `spec_edits_kept`, look at
  what it names. Edit the spec of the newest file, and leave `carried` alone.
- A word that no check reads is a FAIL, and so is `touches` with a part that does
  not exist: a misspelt promise would never be tested. Remarks go under `"note"`.
- `allow` turns a WARN into a note. A FAIL cannot be allowed: fix it, or say in
  the part's own field that it is meant.

Write the spec before building, from the reference. Changing a limit later
needs a reason in `log.md`; loosening one to pass is a failed check.

## What the numbers mean

Starting targets, to be tightened by the job. "Fact" follows from optics or
topology. "Start" is a working value: report it, and judge by the noise.

| Measure | Catches | Blind to; how it gets gamed | Target |
|---|---|---|---|
| Outline overlap (IoU) | size, proportion, pose | anything inside; large areas hide small parts, so add `--part` | start: 0.97 rigid, 0.93 person |
| Part overlap, `--part NAME=MATTE` | a handle, collar or lid inside the outline | needs a matte of that part, and the `parts` look | start: 0.9 |
| Boundary distance, % of height | local bulges and gaps | depth | start: mean under 0.4 |
| Worst places (mm, direction) | the next thing to fix | a part that only sits in the wrong place shows as too big on one side and too small on the other: move it | work the list top-down |
| Interior edges | misplaced panel lines, pockets, folds | print and shadow in the photo pollute it | report |
| Face ratios | which feature is wrong, and which way | depth; views past 45 degrees; light unlike the photo's (render with `shots --lights`); the detector leans towards an average face | start: each within 3% |
| Held-out view | overfitting, wrong lens | useless if it was AI-made from the fitted view | no worse than before |
| Colour difference, `Lab_model_minus_reference` per region | wrong tone, and which way | light: solve it first with `lights` | report |
| `lint` FAIL | a broken asset | likeness, beauty | fact: 0 |
| Contact and balance | floating handles, sinking feet: the most common fault in AI-built models | intended gaps: declare them. Balance takes mass from surface area, as if all were thin shells: for a heavy base, `allow` it and say why | contact: fact; balance: estimate |
| Faceting, 1 px sagitta | polygon outlines | cannot see wrong curves | start: at most 5% of the curved edge length above 1 px |
| Texel density | blurred close-ups | an upscaled blurry map passes: look at `flat` | start: 1 texel per px. `lint` screens the median of the largest map and warns below 0.67 |
| `pose-test` | joints that collapse or fold through, cloth that pokes | style of motion; volume once covered skin was removed; the deepest 0.5% of a garment's vertices, which are left out: look at the renders; a part that no bone moves is named, and `lint` judges it | volume 6%, collapsed 5% and turned 6% of the joint's skin, poke 4 mm |

There is no realism score. Realism is a list of absent faults plus blind
comparison. A perceptual or identity network may gate a finished candidate; it
never drives vertices, because it will find a shape that fools it.

## Noise

The first round makes the noise cameras: each view turned by 2 degrees either
way. Later rounds look through the same ones, from the file the first one wrote.

```
m3d shots round1.blend --cameras cameras.json --jitter 2 --looks studio,parts --out s1
m3d shots round2.blend --cameras s1/cameras.json --looks studio,parts --out s2
m3d compare --ref refs/front.png --matte refs/front_matte.png --render s2/front__studio.png \
  --jitter s2/front_plus__studio.png s2/front_minus__studio.png --cameras s2/cameras.json --camera front \
  --part handle=refs/handle_matte.png --parts-render s2/front__parts.png --prev c1/report.json --out c2
```

A change counts as better or worse only when it has the same sign in all three
pictures, for the whole outline and for each `--part`.

## Reading images without fooling yourself

- Never guess a pixel: `sheet photo.png --ruler --crop x0,y0,x1,y1 --out r.png` draws
  the rulers, `--mark x,y` shows where your reading lands, and `matte photo.png
  --polygons outline.json --out part.png` fills an outline into a part or ignore mask.
- Use overlays, crops of equal size, and one look at a time: `clay` for form,
  `raking` for lumps in the mesh (it leaves normal maps out), `flat` for painted light, `back` for flipped faces,
  `wire` for flow, `uv` for stretch, `beauty` for realism.
- A fault in `flat` belongs to colour, in `clay` to geometry, only in `studio`
  to material. Not so under clear layers: `flat` may show the source model's eyes without iris.
- `parts` shows what lies in front: to mask an iris, hide the clear cornea in a second run.
- `compare --prev` gives a verdict only when camera, pose, hidden objects and, for the face,
  light are the same in both rounds. It says which one changed: render the older model again
  that way. Render all looks of a round in one `shots` run, with the `cameras.json` that the
  first round wrote: it also holds the place of the lamps.
- A finding counts when you can name its place and turn it into a number or a parameter.

## Asking a reviewer

Give a fresh context the final images beside the references (`sheet`), not your reasoning
or your numbers. Its claim to break: "this is finished". To settle which of two versions is
nearer, ask about one trait at a time ("whose jaw width is closer to the reference?", not
"which is better?"), and ask a second fresh context with left and right swapped: answers
that follow the side are no preference. A reviewer finds faults and breaks ties, and does
not overrule a measurement.

## Final protocol

Run on the exported, re-imported file:

1. `lint --spec` with the real `--px-per-mm`: no FAIL, every WARN explained.
2. `compare` through every reference camera, with noise, and `--part` for every
   part that matters: the whole outline does not notice a pocket in the wrong place.
3. `shots --turntable 8 --elevations 35,-25 --looks studio,clay,beauty`, close-ups
   with `--focus` on each hero part (`face` for a rigged person), and `raking` and
   `back` for the same.
   Look at every image at full size, with the spec's part list in hand.
4. When rigged, `pose-test FILE --out poses`. Look at every pose, front and rear, those that passed
   too, for cloth that crosses cloth, limbs or straps: the numbers only measure cloth
   against the skin it covers. They judge no hair (`not_judged`): where it reaches the
   collar, look at head turns with `shots --pose`. `null` and skipped poses are not tested; report them so.
5. A refuter: a fresh context gets the images and the claim "this is finished"
   and looks for the strongest evidence against it. Fix or report each point.
   If there can be none, do it yourself from the sheets alone, as late as you can, and say so.

**Accept** when the spec holds and the reviewer finds nothing above cosmetic.
**Best effort** when it is sound but a likeness or realism claim is open: name it.
**Stopped** when an input or permission is missing: say which.
