# UVs, colour, materials and light

## UVs

- Seams go where the real thing has them, or where nobody looks: inner arm,
  back of the head, under a lip. Cut until `uv` shows even, square checks.
- One texel per pixel at the closest view: `lint` measures it. A 4K map covers
  about 1 m2 at 4 texels/mm. Give faces and hands more than soles and linings.
- Gaps between islands: 4 texels per 1K of map, or colour bleeds at distance.
- Mirrored or stacked islands only where the finished surface may repeat exactly;
  declare `uv_shared`. What gets a photo (`project`) or its own wear needs a place of
  its own on the map, or one cheek shows the other's mole.

## Base colour holds no light

Colour is what the surface reflects, so shadows, highlights and bounced light
do not belong in it. `flat` shows them at once.

- Projecting copies the photo's pixels into what you deliver. Before that, see that the recorded permission covers
  textures that are sold or passed on. From a photo that is "reference only", measure tones and
  shapes, and make the texture yourself.
- From a photo: `project --delight` with a matte that leaves out hair, strong
  highlights and cast shadows. It removes soft light only. Fill the rest from a
  measured tone, not from shadow pixels.
- Project after shape and camera pass `compare`; check the seam in `flat`.
- The unseen side is invented. Use the base material in the painted area's
  median tone; `--mirror` copies scars and text too.
- Text and logos: redraw them as sharp decals at 8 texels/mm. Projected text
  is mush.

## Values

| Material | Base colour, linear | Roughness | Note |
|---|---|---|---|
| Skin | light .6/.42/.34, medium .45/.28/.20, dark .12/.06/.04 | .35-.65 by zone | subsurface weight 1, radius 1/.35/.2, scale 0.003-0.004 m (`human` uses 0.0032). Measured skin: red light travels 3.7 mm, green 1.4, blue 0.7 |
| Eye white | .75/.68/.62 | .2 | under a clear layer of .02-.05 |
| Teeth | .7/.62/.5 | .2-.3 | some scattering; never white |
| Cotton, wool | by dye, .05-.7 | .7-.95 | sheen .2-.5 |
| Bare steel / aluminium | .56/.55/.53, .91/.92/.92 | .15-.5 | metallic 1 |
| Gold / copper | 1/.77/.34, .95/.64/.54 | .1-.4 | metallic 1 |
| Painted metal | paint colour | .2-.5 | metallic **0**: paint is not metal |
| Plastic | by colour | .25-.6 | |
| Varnished wood | .15-.4 brown | .2-.4 | raw wood .6-.8 |
| Glass | transmission 1 | 0-.05 | real thickness, IOR 1.5 |
| Rubber, coal | .03 | .7-.9 | about the darkest matt thing |
| Paper, snow | .8-.9 | .8-.9 | about the lightest |

Metallic is 0 or 1. Between them lies only a blurred mask edge.

## What separates real from plastic

1. **Roughness varies**, by 0.05-0.15, in patches and in fine grain, from
   handling and wear. This does more than colour variation.
2. **Relief at real scale**: pores 0.1-0.3 mm, cotton weave 0.3-0.5 mm, orange
   peel on paint 1-3 mm. Set noise scale in object units and measure it against
   something known.
3. **Colour varies slowly** by 5-10%, and never as even noise.
4. **Edges catch light**: see the bevel table in
   [hard-surface.md](hard-surface.md).
5. **Scattering in the right units.** Blender's Subsurface Scale is in metres
   and starts at 0.05, which makes wax. Over 0.006 a face loses its pores and
   the edges of its lips. Check an ear lit from behind.
6. A photo-based skin colour already contains scattering: lower its saturation
   a little before adding more.

## Light for judging

- `studio` is for measuring: neutral lights, Standard transform, set so that an
  18% grey card reads mid-grey. Never fix a material by moving these lights.
- `beauty` is for realism: a real environment and AgX. Judge it in at least two
  environments (`--hdri FILE`, or `forest`, `sunset` and the others that ship with
  Blender); a material that works in one is tuned to it.
- `raking` is for lumps in the mesh; relief from a normal map shows in `studio --key`. Frontal light hides everything.

## Matching the colours of a photo

A photo shows colour times light, so the two are solved in turn, never at once:

1. Fit the shape first. Give every part a plain, plausible material, and give one
   thing whose colour you know (paper, white ceramic, the eye white) its true one.
2. `m3d lights MODEL --ref photo --cameras c.json --camera NAME --matte m.png --out lights.json`
   finds sky, directions and tint. Read `error_of_255` against
   `error_of_one_flat_colour`: if it is not far lower, the shape or the matte is
   wrong. A strong tint means that a material's colour leaked into the light.
3. `shots --lights lights.json`, then `compare --regions`: each region reports how
   much lighter, redder and yellower the model is. Correct the material, in
   linear colour, and render again under the same lights.
4. Check the result in `beauty`, in another environment. A material that only
   works under the solved light has the photo's shadows in it.

It finds soft and broad light well. It does not find a hard shadow's edge, or
what an object out of the picture reflects.

## A material taken from a photo

For wood, stone or cloth seen at an angle: cut out a flat patch, straighten it
(four corners of a known rectangle), divide out the slow change of brightness
(a wide blur), and only then tile it or extend it by noise of the same scale.
Compare the patch and a render at the same size, side by side. A CC0 scan of the
same material often beats it.

## Colour management

Colour images are sRGB; roughness, metallic, normal, height and masks are
Non-Color. `lint` fails data read as colour and warns of colour read as data. Save textures with `image.save()`;
`save_render` bakes the view transform in. glTF packs roughness in green and
metallic in blue.
