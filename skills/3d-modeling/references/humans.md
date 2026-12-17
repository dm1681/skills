# People

Adults only: `human` refuses child ages, and dresses the body by default.
The base is MPFB's (CC0): one all-quad skin, UVs, rig, about 1,250 morph targets. It
needs the MPFB extension in Blender; ask before installing it.

## Order of work

Body before face: the face's camera hangs on the body's height, so a body changed
later makes the face cameras stale.

```
m3d camera srgb photo.jpg --out refs/front.png      # every photo first: wide colours to sRGB, and upright
m3d human basis work/basis.npz --groups all --macro macro.json
m3d pose-fit --basis work/basis.npz --joints joints.json --out pose           # when a photo shows the body
m3d search body.py --task body.json --out body --optimise 1500
m3d pose-fit --basis work/basis.npz --joints joints.json --weights body/best.json --out pose   # again, on the fitted body
m3d face-fit --basis work/basis.npz --views views.json --fixed body/best.json --out fit1
m3d face-refine --basis work/basis.npz --views views.json --fit fit1 --look look.json --out fit2   # keep fit1 if the rules below say so
m3d human create work/h.blend --basis work/basis.npz --weights fit2/weights.json --look look.json
m3d lint work/h.blend --spec work/h.spec.json      # clothes you promised are missing until step 5
m3d pose-test work/h.blend
m3d shots work/h.blend --cameras fit2/cameras.json --looks studio,clay --jitter 2 --out s_face
m3d compare --ref refs/front.png --matte refs/head_matte.png --ignore refs/not_head.png --render s_face/front__studio.png --clay s_face/front__clay.png --jitter s_face/front_plus__studio.png s_face/front_minus__studio.png --cameras s_face/cameras.json --camera front --face --out c_face
m3d shots work/h.blend --pose pose/pose.json --cameras pose/cameras.json --looks studio,clay --jitter 2 --out s_body
m3d compare --ref refs/body.png --matte refs/body_matte.png --render s_body/ref__studio.png --clay s_body/ref__clay.png --jitter s_body/ref_plus__studio.png s_body/ref_minus__studio.png --cameras s_body/cameras.json --out c_body
```

Once `lights` has found the photo's light, render the face shots with `--lights` before you trust a gap of a few percent in a face ratio.

`macro.json`: `{"gender": 0.2, "age": 0.5, "weight": 0.5, "muscle": 0.5, "height": 0.5,
"race": {"asian": 0, "african": 0, "caucasian": 1}}`, the three of `race` adding up to 1,
each from 0 to 1, age from 0.5 (25 years). `human create` adds its parts to an
`h.spec.json` that is already there: write size, budget, `closeup_px_per_mm` and the
parts you promise into it first, and the height with shoes on but without hair and hat. Every field of `look.json` with its default:
`m3d human create --look defaults -`.

A full-figure photo ends up with two cameras, each for one pose:
`pose/cameras.json` with `shots --pose pose/pose.json` for body and clothes, and
the face camera with the rest pose, for the face alone. `not_head.png` covers body,
clothes and whatever hides the head, but leaves the plain background round jaw, ears
and crown visible: the inverse of the head matte would hide a head that is too big. `lights` and `project` take the same `--pose` as `shots`:
whoever uses the pose's camera needs it. When the face is cut from that same photo,
it has the same lens: give `face-fit` that `mm35`, with `"mm35_sigma": 0.03` if it came
from EXIF and without a sigma if `pose-fit` assumed it. Both cameras were solved with
bare feet on the floor: when shoes raise the person, use the copies that
`garment --cameras` writes.

1. **Macro first.** Choose sex, age, build and ancestry values that already
   resemble the person. The prior pulls towards this body, so a wrong one costs
   more than any target can repair. Try three and keep the best `compare`. `human create`
   prints `stature_m`: move `height` in `macro.json` until it is right, then make the basis.
2. **Pose and camera of a full figure.** Mark the joint centres, inside the limbs
   and not on the clothes, and run `pose-fit`. One picture does not say whether an
   arm points towards you: answer its `ambiguous` list with `nearer` or `farther`,
   then look at what it calls `undecided` (moves over 8 cm between poses that fit alike).
   It does not solve the lens: put `"f"` in `joints.json`, the `f_px` from `camera exif`,
   or else distance in m x figure height in px / stature in m. Left out, it is taken as
   50 mm, and a phone's nearness ends up in the body's proportions. Turns you add to
   `pose.json` by hand (head, hands, feet) are gone after the next `pose-fit`: add them again.
3. **Body.** `search` with a build script that calls `human.body`, in that pose:
   ```python
   import sys, json, numpy as np; sys.path.insert(0, "<skill>/scripts/bl"); import human
   B = dict(np.load("work/basis.npz")); P = json.load(open("pose/pose.json"))
   def weights(**p): return human.targets(B, p)
   def build(**p): human.body(B, weights(**p), pose=P)
   ```
   Parameters are the `sliders` that `human names --like torso` lists, with `__` for
   `/`, each `[-1, 1]`: 0 is the neutral body. Never search the two targets of a pair
   separately: both end half on. One `search` has one pose: its views must show the same one. What the pictures cannot see returns to 0, and is
   listed. Fit heights before widths before girths. The search compares a bare,
   bald, barefoot body with a dressed outline: mark loose cloth, shoes, hands that are not open and hair that
   hangs over neck or shoulders as `ignore`, fit what shows (neck, wrists, ankles,
   shoulders), and assume the rest.
4. **Face.** See below.
5. **Look**: eyes, brows, hair, skin, then clothing
   ([cloth-and-hair.md](cloth-and-hair.md)). For a likeness, paint the skin from the photos once shape and cameras
   pass (`project --delight` with a skin matte, if the photo's permission covers textures, see [surface.md](surface.md)): brows, lips and marks carry much of it, and `compare --face` cannot see them.

## The face

Likeness is bone and fat before it is colour. In order of weight: skull and
jaw outline, eye spacing and lid shape, brow height, nose length and bridge,
mouth width and lip height, then the rest.

**1. Points.** `face-fit` writes `marks_<view>.png`, each feature enlarged with a ruler in image
pixels, and `points.json` with what it used. The detector's points are the first limit, so correct them
in `views.json`: two or three passes.

- Mark only places that you would find again in another view: eye corners, lids, lip line, nostrils, nose tip, chin.
  The outline of a turned head slides over the skin, so **never move a jaw or cheek point onto the
  outline** because it lies inside it. Leave out what is hidden or unsure, and never copy the detector's
  points into `points` unchecked. Give your own error as `--point-sigma`.
- **Give every view its lens**: `"mm35"` from `m3d camera exif`, with `"mm35_sigma": 0.03`.
  Without EXIF, judge the distance (selfie 0.4 m, portrait 1.5 m):
  mm35 = distance in m x face height in px / 0.19 x 43.3 / diagonal of the whole photo in px.
  Left out, it is taken as 85 mm, and a phone's is near 26.
- A full-figure photo can be given whole: the tools look closer for a small face by
  themselves. Under about 100 px from chin to hairline the points are coarse, so ask for a
  closer picture. To place points by hand, cut the head out and give that.
- A crop needs `crop_of`, or the view direction comes out wrong; `mm35` then still
  belongs to the whole photo.
- A smile or open mouth belongs in `drop`, or it becomes bone structure. Give no
  hand points there either, and mask what else the expression moves (cheeks, a dropped jaw) with
  `"ignore"`. `compare --face` and `project` do not know `drop`: cover the same features in their ignore masks.
- Keep symmetry until corrected points in several views prove otherwise. Then
  `--asym`: real faces are uneven, and a perfect mirror looks artificial.

**2. Refine.** `face-refine` renders the fit through its cameras under the photo's own
light, measures where each patch of skin would have to move, and refits.

- It builds the head without scalp hair. Paint the photo's hair, its hairline and
  the shadow that it casts into `"ignore"`, and beards, glasses and hands with it. With a large part of
  the face masked, such as a beard, use `--rounds 1`.
- Give `--look` the person's skin tone, brows and stubble: to this method a wrong
  shade is a wrong shape.
- Never chain it on its own result: the misfit keeps falling while the shape drifts where no picture sees it.
- Look at `flow_<view>.png`, and at the `clay` turntable beside that of the fit. Grooves and bulges that
  the photo lacks mean: go back to `face-fit`'s result.

**3. Which result to keep.**

| Photos | Do |
|---|---|
| Three or more | Mark one `"held_out": true` **before the first `face-fit`**: a picture that shaped the face cannot judge it. Keep corrected points only if that view likes their fit better than the detector's alone. Then refine. `face-refine` picks its round by that view, so the score flatters a little |
| Two | Fit both, correct the points, refine, and report "no held-out test" |
| One | The detector's fit, then refine. Corrected points are a gamble here: build that fit as well, render both through the cameras of one, and keep it, unrefined, only if the head's outline in `compare` or a fresh reviewer prefers it |

`compare --face` cannot decide between points, as it reads the same detector.

**How far to trust it.** Tested on rendered heads made with the same targets, never on photographs. Median surface
error: base 2.0 mm, detector's fit 1.6, refined 0.9 from three views and 1.1 from one; with corrected points 0.7
from three. From one photo, refining a corrected fit made two of four faces worse. Real photos will do worse:
never report these figures as the accuracy of a likeness. No photo tells how large a head is: check its
height against the body's. A face far from the base stalls more than 1 mm off and needs a scan.

- `misfit_pct_of_eye_span` under 1 with a wrong likeness means the points are
  wrong or the targets cannot make that shape. Go on to a scan.

**Beyond the targets** (tested on a clean synthetic scan only): make a head from the best picture with an image-to-3D
tool you may use. Cut hair, glasses, clothes and invented surfaces out of it and leave the holes: `wrap`
takes hair that lies close for skull. Mark 12 or more pairs (eye and mouth corners, nose tip and
base, chin, jaw angles, forehead, ear roots; none below the neck); `pick` reads the scan's coordinates off a render.
Then `wrap --weights fit2/weights.json --only head` (without `--weights` the fitted body is lost) and
`human create --verts`. Compare the skull with the head before, in `clay`, and check that lid edges and lip
borders landed on lid edges and lip borders: add pairs there if they did not.

## Numbers to hold against the model

- Eyeball 24 mm across; iris 11.8 mm, pupil 2-8 mm, 2-4 in bright light. The upper lid covers
  1-2 mm of iris and the lower lid touches it. White all round reads as fear.
- The outer eye corner lies further back than the inner one by several mm, and
  the mouth wraps round the teeth. A face flat across the eyes and lips is the
  usual fault of front-only fitting.
- Eyes at half the height of the head. Ears between brow and nose base, leaning
  back. Head about 1/7.5 of stature. Fingertips at mid-thigh, wrist at the
  crotch. Hand as long as chin to hairline; foot as long as the forearm.
- The neck leans forward. Shoulders slope. Relaxed fingers curl more towards
  the little finger, and the thumb lies in another plane.

## What makes it look alive

`human create` supplies these; keep them when you replace a part.

- **Eyes in two layers**: a clear bulging cornea over a recessed iris, so the
  catchlight sits in front of the colour. Sclera off-white and a little pink;
  lashes on both lids.
- **Skin in zones**: redder cheeks, nose, ears and lips; smoother and oilier
  forehead and nose; pores that catch light; scattering of 3-4 mm for red.
- **Edges that are soft**: lids 1-2 mm thick.
- Not supplied, and worth adding for a close-up: a thin wet line along the lower
  lid, fine facial hair, and colour painted from the photos (`project --delight`
  with a skin matte, once shape and cameras pass; `--size 4096` if the photo holds it).
- Set `skin.tone` from a lit, matt patch of the photo in linear colour, and
  judge it in `beauty` beside the photo. Photos already contain their light.

Compare `--looks studio,beauty` on `--focus eye_l:20` and `--focus face:20`. If it
looks like a doll, the order of causes is: eyes, brows and lashes, skin relief
and roughness, hair. It is rarely the fit.

## Expressions and the rig

The rig follows the fitted shape. Run `pose-test` after the first fit, not at
the end. Viseme and face-unit packs are separate CC0 downloads; after a strong
`wrap`, test jaw-open before promising expressions. Before the first shape key on `body`, apply
its `subdivision` modifier: exporters leave it out of a mesh with keys, and Blender
cannot apply it afterwards. **A blink needs work**: the lashes
hang on the head bone, so the lids would close without them, and `pose-test` does not
look at lashes. Give every lash the movement of the lid at its root, over its whole
length, then look at the eye open, half shut and shut, in close-up, in the exported file.
