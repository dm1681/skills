# Reading the reference and solving its camera

A model fitted through the wrong lens stores the lens error as shape: a close
selfie fitted at 85 mm gives a big nose and small ears. What sets perspective
is **distance**; focal length only crops.

## Read the picture first

Write down, per reference:

- what it is: photograph, render, or drawing; cropped or not; mirrored or not
  (text, shirt buttons, a known asymmetry);
- which parts it shows sharply, softly, or not at all;
- view direction from the nose or the object's own axes, never the file name;
- pose and expression, as something to remove: the model is built neutral;
- where the light comes from, from cast shadows and eye reflections, so that
  shadow edges are not read as form.

Cut a matte with `m3d matte` on plain backgrounds. On a busy one, use a
segmentation tool you may use commercially (BiRefNet is MIT; the weights of its V2 also come under DINOv3's licence) and test the
result with `m3d matte IMAGE --check MATTE`. Look at the overlay at 100%:
a matte that is 3 px fat is a model that is 3 px fat.

## Solve

| You have | Use |
|---|---|
| A person's face, any number of photos | `face-fit`; it solves camera and shape together |
| A whole person | `pose-fit` from joints you mark: the camera's place and the pose together; the lens goes in as `"f"` |
| Cups, plates, bottles, wheels | `camera circles`: points on two or more circles round one axis. One known radius sets the scale; `--from-below` for a thing overhead; `marks` for the turn, see "Several pictures" |
| Six or more points of known position, not in one plane | `camera points` (four corners of a chair's seat and two points on its back, a box, a wheel and its axle) |
| A box-like thing or a building | `camera lines`: segments along two or three axes give lens and direction; then `points` with `--f` for the place |
| A full photo with metadata | `camera exif` for the lens, then `points` with `--f` |
| A drawing or orthographic sheet | no physical camera: use `ortho_px_per_m` in the camera file |
| None of these | block out the subject roughly, click points on it, use `points` |

Run every photo through `m3d camera srgb photo.jpg --out photo_s.jpg` first, and mark points on the
copy: it brings wide colours (iPhone, Adobe RGB) to sRGB and turns the picture upright. The other
tools refuse a file that needs it. Convert HEIC to JPEG before, metadata kept; name the copy `.png` if
it has transparency; over about 3000 px add `--max-side 2500`, as renders are as large as the photo.
No lens distortion is modelled: in a close picture by a wide phone lens, trust the middle more.
Click on zoomed crops, and state your real precision with `--click-px`.

`points` and `circles` return the best lens **and the range that fits equally
well**. A wide range is normal past 1.5 m. Then guess the **distance**, not the
lens: a selfie 0.4 m, a portrait 1.5 m, a full figure 3-5 m, a product 0.5-1 m.
The focal length in pixels is distance x size in pixels / real size; for a face,
f = distance x height in pixels / 0.19 from chin to hairline. Pass it with `--f`, or
the lens with `--prefer-mm`, mark it assumed, and expect depth to carry the error.

A crop has lost its centre, and a solver that assumes the middle gets the view
direction wrong. Solve on the whole photo, or say where the crop was cut:
`--crop-of W,H,x0,y0` for `camera`, `crop_of` in `face-fit`'s views and `pose-fit`'s joints, `pp` (the photo's
centre in crop pixels) in a camera file.
Lens millimetres in this toolkit are 35 mm equivalents measured on the image diagonal.

Check each camera by its overlay (`--overlay`, `face-fit`'s `overlay.png`), not
by its error alone: a wrong camera can fit a few points well.

A camera file holds `{"cameras": {"name": {"size", "f", "R", "t", "pp"}}}` in
pixels and metres, x right, y down, z forward: X_cam = R X + t. A front view from -Y
has R = [[1,0,0],[0,0,-1],[0,1,0]]. A parallel view has `ortho_px_per_m` for `f`, and
everything must still lie in front of it, (R X + t)[2] > 0, or it is not drawn. All tools
read and write this file, but `pose-fit` and the face tools need `f`: no parallel views there.

## Scale

In this order: a stated size; something standard in the picture (door leaf
2.0 m, chair seat 450 mm, credit card 85.6 x 54 mm, drinks can 66 mm wide);
for a face, the coloured part of the eye, 11.8 mm on average and 10.8-12.8 mm in nearly every adult, or
the distance between pupils, 63 mm on average and 52-78 mm in range; else the
usual size of such a thing, marked assumed.

## Several pictures

- Same subject, same time: solve all cameras and fit one shape to all; from three pictures up, hold one out.
- Rings look the same from every side: to tie several pictures of a mug to one model, give `camera circles`
  `"marks"`, a handle, spout or seam whose place in the model you know. Without one, say that the turn is assumed.
- Pictures that disagree (drawn sheets, AI-made turnarounds): name a governing
  picture per region, front for widths and heights, side for depth. Compare
  landmark heights across views first; over 2% of height apart means they
  describe different shapes. An average of two shapes is neither.
- AI-made extra views are guesses. Of the fits only `search` can weigh a view down (`"weight"`):
  keep them out of `face-fit` and `face-refine`, and never use one as the held-out check.

## One picture

It fixes width and height and leaves depth open. Take depth from a prior:
the human base, symmetry, roundness of turned parts, the usual depth-to-width
ratio. Then check the eight-sided turntable for a cardboard look, and report
the depth as assumed.

## Stylised references

Fit the drawing's proportions as drawn and turn the realism numbers for
anatomy off (big eyes are the design). Topology, contact and shading checks
stay on: lumps show more under simple shading, not less.
