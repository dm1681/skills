# Clothing and hair

## Garments

A garment is panels, seams, thickness and tension. A body mesh pushed outwards
is a diving suit; use that only for tight knitwear and gloves.

**On a human, start with `m3d garment`.** It cuts the cloth to length, drapes it,
marks its UV seams (stitching and seam relief that the reference shows are yours to add), skins it to the rig (cloth you model yourself needs its own Armature modifier, weights alone do nothing), and removes the undersuit and older cloth that it
covers (the skin stays):

```
m3d garment h.blend h1.blend --kind trousers --set ease_mm=18
m3d garment h1.blend h2.blend --kind shoes --cameras pose/cameras.json --cameras fit2/cameras.json
m3d garment h2.blend h3.blend --kind shirt --set sleeve=0.3 --set hem_m=0.1 --set fullness=0.015
```

The order is the order of dressing: trousers or skirt, shoes, then the shirt that
hangs over them; a tucked shirt goes first. Shoes lift the whole person by the sole,
so every camera solved before looks that much too low: fit body and face
first, pass those files with `--cameras`, and use the `_shod` copies from then on.
Fit `ease_mm`, length and `fullness` to the photo with `shots --looks parts` and
`compare --part`. The result is a well-fitting block. Collar, placket, cuffs,
pockets, belt, laces and prints are yours to add, and they are what makes it a
garment rather than a tube. Then `lint` and `pose-test` again: a long hem may
sink into the lap when sitting; look at that render before you accept it.

An open jacket over a shirt is not for `garment`: it removes the shirt that the jacket covers,
also where the opening should show it.

**For anything else**, or for a tailored piece:

1. Cut it from the body: duplicate the faces it covers and offset them. Ease
   is measured round the body, so the gap is a sixth of it (`ease_mm` of `garment` is that gap, not the ease round the body): T-shirt 8-15 mm at the
   waist, shirt 15-25, coat 25-45.
2. Give it its own topology: even quads of 8-15 mm, loops round the neck,
   sleeves and hem, rows at elbows and knees.
3. Drape it with cloth simulation: pin the waistband or collar, and collide with
   **one closed, smoothed shell** of body and undergarments, not with the
   separate parts: cloth catches between fingers, arms and trouser legs. 40-100
   frames. Silk 0.1 kg/m2, shirt cotton 0.15, denim 0.4, wool coat 0.5.
4. Turn every open edge inwards by 10-25 mm as a hem. Fabric: shirt 0.5-1 mm,
   denim 1-1.5 mm, coat 2-4 mm, belt 3-4 mm.
5. Add seams as geometry or normal map, with stitching at 2-4 mm pitch.
   Buttons, buckles and zips are separate, rigid parts on one bone.
6. Copy weights from the body, limit to four bones, run `pose-test`,
   and only then delete skin that can never be seen.

**Folds say what the cloth hangs from.** They start at tension points
(shoulder, elbow, knee, crotch, button) and fade out. Equal waves everywhere
read as noise. Stiff cloth makes few, broad folds; thin cloth many, narrow ones.

Cloth shading: sheen weight 0.2-0.5, roughness 0.7-0.95, weave as a fine normal
map at real scale. Cotton has no visible highlight, satin a long soft one.

## Hair

Build silhouette, then flow, then clumps, then strays. Compare the mass against
the reference's outline before making a single fine strand.

- `human create` grows strands: lengths by zone, part, comb direction, lift,
  curl, volume, density, melanin and redness. Set the lengths from the picture
  in mm, then try comb, lift and volume one at a time: `shots` through the
  reference camera, `compare`, and a `sheet` of the variants. `search` cannot
  help here: hair is not made by a build script.
- Hair is grown on the bare body. `garment` lays what would run under the new cloth
  over it (`strands_laid_over_it`), but a hood, a hat or cloth of your own does not:
  look from behind and from both sides.
- Below the jaw, long hair follows what it lies on. Cards from `portable` are skinned that way and
  keep it in an export and an animation; strands are carried along by `shots --pose` and `lights --pose` only, and
  turn stiffly with the head in an animated .blend. Neither swings or falls by its own weight. Look at a head
  turn, a nod and a raised arm from four sides: `shots --pose turn.json --turntable 4`, with `{"head": [20, 0, 35]}` in the file.
- It makes loose hair of any length, with a parting that fades out 1.5 to 6 cm behind the middle of the scalp. Tied-back
  hair, buns, braids and tight curls need guides or cards of your own.
- `part` is the subject's own side. `comb` is [away from the parting, towards the
  back]: [1, 0.5] falls to both sides and back, a negative second number brings
  it over the forehead, a negative first one combs it over its own parting.
- The hairline is irregular and thins over 5-10 mm, with fine short hairs. A
  hard edge is a wig.
- Natural hair is coloured by melanin: black 0.9 and up, brown 0.5-0.8, blond
  0.1-0.3, and redness apart. Pure black or pure yellow reads as plastic.
- Brows and lashes are hairs too: brows 5-10 mm long, turning from upright at
  the nose to flat at the temple. Lashes 8-11 mm above, shorter below, clumped.

For engines that cannot take strands, `m3d portable` makes cards from them, each
following a lock, with cut-out alpha, not blended: blended cards flicker. More
`--cards` hide the scalp better. It writes what `lint` has to know
about them into `<out>.spec.json`; for cards of your own copy those entries.
Where cards pass through something solid, as glasses or an eye patch, `lint` says so.

Look at the parting close up: card roots in even steps or the same lock side by side read as
a comb. Change `--seed` or add cards there.

Hair stays the weakest part of automated builds. Say so in the report, and
show it close up.
