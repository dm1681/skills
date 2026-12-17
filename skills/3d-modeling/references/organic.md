# Creatures, plants, rocks, food, statues

Code that places vertices one by one does not make anatomy. Get the volume
from something that can, then give it clean topology.

## Where the volume comes from

1. **A near base.** Two arms and two legs with a human face: start from
   [humans.md](humans.md) and push targets and proportions.
2. **A scan or an image-to-3D mesh** ([routes.md](routes.md) for licences).
   Feed a clean, evenly lit picture with alpha. Expect about a million uneven
   triangles, light baked into the colour, eyes and teeth painted on.
3. **A volume script**: skeleton first, then muscle masses, then surface.
   Skin modifier or metaballs for the body plan, joined by voxel remesh; then
   displacement in three scales, large to small, masked by where it belongs.
   This is honest for rocks, trees, bread and coral, and weak for faces.

## From volume to asset

1. Scale to metres, stand it on the ground, and cut away what should be a
   separate part: eyes, teeth, claws, horns, tack. Model those properly.
2. Retopologise: voxel remesh to close it, then
   `bpy.ops.object.quadriflow_remesh` for even quads (`use_mesh_symmetry` for
   symmetric animals). It knows no regional density: cut eyes, mouth and paws
   loose and remesh them finer, or add loops there by hand.
3. Shrinkwrap the new mesh to the source, then check distance and normals.
4. Unwrap, with seams where the underside or fur hides them.
5. `m3d bake work.blend baked.blend --objects low --high source` (add `--maps
   normal` for a source without materials, which keeps the low mesh's own): start with `--cage-mm` at twice the
   largest gap between the two. Skewed or dark patches are a cage too small.
6. Judge outline and form in `raking` beside the source: it shows geometry only, so a
   normal map that is missing looks the same there. Judge baked relief in `studio`,
   through the same cameras, with `--key=1,-0.2,0.2` and then `--key=-1,-0.2,0.2`:
   the same bumps as the source, lit from the same side. Flat, doubled or inverted
   means the map is not connected, the cage is wrong, or green is flipped. The
   outline needs real triangles; a normal map does not change it.

## Reading anatomy

- Place the joints first. A dog's "backward knee" is its heel; a bird's knee
  hides in the body. Wrong joints cannot be fixed by surface detail.
- Weight shows: feet spread and flatten, bellies hang, the neck meets the
  shoulders through muscle. Check the balance in `lint`.
- Asymmetry everywhere: no two leaves, scales or stones repeat at close range.
- Skin folds run across the direction of bending. Scales and fur follow flow
  lines from nose to tail.

## Plants, rocks, ground

- Leaves are curved cards with thickness at the stem and light through them:
  a Translucent BSDF mixed in at 0.2-0.4, warmer than the front. Transmission in
  Principled is glass, and wrong here.
- A rock is planes first, then broken edges, then grain. Noise on a sphere
  reads as a potato.
- Bury the base: nothing natural touches the ground along a line.
