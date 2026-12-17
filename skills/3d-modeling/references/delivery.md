# Rigging, deformation and export

## Topology that bends

- Rings round eyes and mouth, with as many vertices on the upper lid or lip as
  on the lower, so that they close without teeth of a saw.
- Three loops at elbows, knees and fingers: one on the joint, one either side.
- Poles (vertices with 5 or more edges) away from creases. No n-gons and few
  triangles where it bends.
- Test early with a provisional rig. A topology change after hair, clothes and
  weights means doing them again.

`human create` has all this. For everything else it is your work.

## Rig and weights

- Choose the rig by its use: `--rig game_engine` for Unreal and Unity, `mixamo`
  for that animation library, `default` for posing in Blender. `pose-fit` bends the
  `default` one: with another rig, shoulders and hips differ a little from its fit.
- At most four bones per vertex, summing to 1. Armature and bone scale 1.
- Twist bones share the rotation of forearm, upper arm and thigh; without them
  the wrist wrings like a sweet wrapper.
- Eyes, teeth, buttons, buckles, armour plates: one bone, weight 1.
- Creatures and other things of many shells: automatic weights often fail on them. Join a copy,
  voxel-remesh it to one closed skin, weight that, and transfer the weights to the real meshes by
  nearest surface. `lint` counts the vertices that no bone moves and shows where the first is.
- Mechanical things: a separate object per moving part, with its origin on the
  hinge axis. Turn each through its whole range, and run `lint` at both ends.

`m3d pose-test` gives volume, collapse, poke and stray weights per pose, with
`--out` for pictures. In a rig without human joints it turns
the 40 bones that move the most skin by 25 degrees, and no bone that holds fewer than
30 vertices; `--poses` replaces that with the thing's own movements. Test the full
body before you delete covered skin. Fix weights first, then joint position, then topology,
then add a corrective shape.

## Level of detail

Spend triangles on the outline and on what bends. Take the budget from the engine or the user.
Without one, a hero prop takes 10-50k and a small prop 1-5k. These tools build people heavy, so
write a budget that their person can meet, or plan the reduction before dressing it:

| Dressed person (shirt, trousers, shoes) with hair cards | Triangles |
|---|---|
| as built | 430k |
| `garment --set cell_mm=18` for shirt and trousers, `portable --cards 250` | 280k |
| the same, and `human create --subdiv 0` | 200k |

Below that, delete covered skin after the pose test, or retopologise; never decimate skin that bends.
Look at the outline after each step. Files get the viewport level of a live subdivision (1 on a person,
where renders use 2): judge the file, not the `.blend`. For lower levels keep UVs and materials the same,
and compare outlines at the distance where the switch happens.

## Export

`m3d export IN OUT` writes the file, opens it in a fresh Blender and reports
what was lost. Read its `problems`: the exporters say FINISHED even then.

- Procedural shaders do not survive in any exchange format: `bake` first, and
  keep the procedural `.blend` as the source.
- People: `portable` first (strands to cards, layered eyes to plain parts), then `bake`, then
  `export`, and lint the file with the spec that `portable` wrote. Cards are a likeness of the strands:
  compare hairline, parting and outline in close-ups, and look for locks that repeat and a shift in colour.
- Lost on the way: stubble (paint it into the colour map), part of the highlight on the eye (use the engine's
  eye shader) and the scattering in the skin (use its skin shader, with depths of 3.7, 1.4 and
  0.7 mm for red, green and blue). Judge skin on the baked `.blend`.
- For a close-up of a person `bake --size 4096`: about 3.9 texels per mm on the face, 2.3 over the whole
  body. `lint` counts the body and warns at 4 px/mm: `allow` that where only the face comes close, else take 8192.
- Meshes hidden from renders are left out of every format.
- Glass and other mixed shaders, which `bake` skips and names: rebuild them in the
  target engine, or give them a plain material.
- Normal maps are +Y (green up) in Blender, glTF and Unity, and -Y in Unreal:
  flip the green channel there, or every dent becomes a bump.
- glTF for web and most engines, FBX for rigs into Unreal or Unity, OBJ for
  static exchange, STL in millimetres and closed for printing.
- 3D printing: `lint` with every part closed, walls 1.2 mm or more for
  filament and 0.8 mm for resin, and parts joined into one shell.
- Subdivision: export at the level where `faceting` passes; engines do not
  subdivide for you.

Deliver: the exported file with all that it refers to (`.bin`, `.mtl`, pictures; open the copy from another
folder to be sure), the `.blend` (pack its images first, or its maps stay
behind), `build.py` with its final numbers,
`spec.json`, `sources.json` with credits, the final sheets, and the report.
