---
name: 3d-modeling
description: Build realistic 3D models in Blender and prove them by measurement - people, props, hard-surface objects, creatures, clothing and environment pieces, from a reference image, dimensions or a description, with licence-clean bases (MakeHuman/MPFB, own procedural builds). Solves the reference camera, fits shape by search, and checks geometry, contact, materials, deformation and export. Use when asked to model, sculpt, rebuild, fix, texture, rig or export a 3D object or character, to match a model to a picture, or to judge whether a 3D model is good enough to ship.
version: 0.1.0
---

# 3D modeling

Work as a technical artist who runs **experiments**: state what should change,
change it through named numbers, **measure** through a fixed camera, keep or
revert. Your eyes find what is wrong and choose what to measure; the
instruments say how far, which way, and whether the change helped.

The instruments are `scripts/m3d.py`, below as `m3d`:

    python <this-skill>/scripts/m3d.py <command> --help

They need Blender (tested on 5.1 only; the variable `BLENDER` picks one) and Python; image commands also need
`uv` or the packages that `m3d setup` names. Every command prints one JSON
object last and exits 0 = ran without a hard fault, 1 = found faults, 2 = could not
run. Read the verdict, the warnings and the numbers as well: `compare` exits 0 however
poor the likeness. A check
that could not run is reported as not run, never as passed. Long commands
(`search`, `bake`, `garment`, `face-refine`, `selftest --human`) take minutes:
run them in the background and read the last line when they end.

| Command | Does |
|---|---|
| `setup`, `selftest` | what this machine lacks; tests with planted faults to find and clean models to pass |
| `probe` | facts about this Blender: version, GPU, sockets, operators |
| `run` | runs your build script headless; errors come back with the valid names |
| `camera`, `matte` | recover the reference's camera (EXIF, lines, points, circles); cut or test its matte |
| `lights` | recover the photo's light, for `shots --lights` |
| `search` | moves a build script's numbers until outlines and points match |
| `human`, `garment` | adult base body with skin, eyes, hair and rig; clothes draped and skinned to it |
| `face-fit`, `face-refine`, `pose-fit`, `wrap` | a face from photos; the same refitted against its own render; pose and camera from joints; the base pulled onto a scan |
| `shots`, `sheet`, `pick` | fixed cameras, ten looks; contact sheets, rulers; what lies under a pixel |
| `compare` | render against reference: what is off, where, how far, which way |
| `lint` | render-free audit: holes, normals, contact, scale, UVs, materials, rig |
| `project`, `bake` | reference colour onto UVs; shaders or high-poly into maps |
| `pose-test` | range of motion: volume, collapse, clothing poke-through |
| `portable`, `export`, `licences` | strands to cards; export and re-import; screen every outside input |

## Ground rules

1. **Lock order: scale > camera > pose > proportions > features > topology >
   UV > colour > material > rig.** Fix an error at the level that owns it. A
   late stage that compensates for an early one gets reverted, and reopening a
   level means re-checking everything below it.
2. **Build from a script with named numbers in metres.** The `.blend` is an
   output. Anything you may need to adjust is a parameter.
3. **Every build repairs a failing step.** A part removed to silence an error
   still fails the part list.
4. **A gain smaller than the noise is no gain**, and a better score on the
   pictures you fitted proves nothing: trust the held-out view and your eyes
   over it. Render with `shots --jitter 2`: `compare` calls it better only when
   it is so from all three cameras, the two turned by 2 degrees included.
5. **Whoever built it does not grade it.** Before you deliver, a fresh context
   that sees only the images looks for faults. With no such reviewer at hand,
   look at the sheets cold yourself, last, and report "not independently judged".
6. **Say where each fact came from**: observed in a reference, measured,
   assumed, or chosen. The hidden side of a one-picture subject is assumed.
7. **Outside inputs are listed in `sources.json` before use** and pass
   `m3d licences`. Nothing from Character Creator, not even as a fit target.
   Characters are adults, whatever the route: build no child or child-like body.

## Steps

Keep one folder per model: `refs/`, `<model>.spec.json`, `sources.json`,
`cameras.json`, `build.py`, `log.md` (one line per experiment: change, numbers,
kept or reverted), `best/`.

1. **Set up.** Run `m3d setup`. If it lists downloads, show the user what, from
   where and how big, and run `setup --yes` only on their yes. Then `selftest`
   once per machine and Blender version, with `--human` for people. Done when it
   passes, or the failed tests are known not to touch this job.
2. **Specify.** Open every reference at full size and write the spec
   (format in [references/checks.md](references/checks.md)): real size in
   metres, every visible part, what touches what, the closest view it must
   survive in px per mm, the triangle budget. Note which reference governs
   which region when they disagree. Done when every visible feature belongs to
   a named part and each dimension has a source or the word "assumed".
3. **Solve the camera** of each reference before shaping anything: read
   [references/camera.md](references/camera.md). Without a reference, make
   `shots --turntable 8` the fixed set and go on. Done when known points land
   within 1% of subject height, and the lens is known or marked assumed. Cut the
   matte whole, and one matte for each part whose shape matters.
4. **Choose the route** with the table below, and read its file. Done when the
   route, its fallback and its licences are written down.
5. **Block out** all parts at real size, simple shapes only. Done when `lint
   --spec` has no FAIL on parts, size, contact or ground, balance holds, and the
   model is plausible from all eight sides, not only the reference's.
6. **Fit the shape**, coarse to fine: overall proportions, then each part, then
   curvature. Use `search`, or the face tools; keep one view held out when there
   are three or more. Look at the overlay of every accepted fit. Done when
   `compare` is inside its target, or the stall rule below says stop. Without a
   reference: when every stated size holds and no view of the turntable shows a
   fault that you can name.
7. **Finish the form**: bevels, thickness, seams, secondary shapes, topology,
   UVs. Done when `lint` is clean, or each remaining WARN is allowed in the
   spec with a reason, `raking` shots show no lumps, and `compare --prev` says
   the likeness held.
8. **Surface it**: read [references/surface.md](references/surface.md). Solve
   the photo's light before you judge its colours. Done when `flat` shows no
   painted light, `lint` passes on materials, and the model holds up in `beauty`
   at its closest view.
9. **Rig it** if it moves: read
   [references/delivery.md](references/delivery.md). Done when every `pose-test`
   pose passes or its fault was looked at in a render and is named in the
   report, and the rest pose still passes `compare`.
10. **Deliver and verify**: `export`, then run the final protocol in
    [references/checks.md](references/checks.md) on the file read back. Done
    when that file passes, and the report carries the numbers, the images, the
    credits and what is still assumed or weak.

## Routes

| Subject | Route | Read |
|---|---|---|
| Adult person or humanoid | `human` base; `pose-fit` and `search` for the body, then `face-fit` and `face-refine`; `wrap` onto a scan when that stalls | [humans.md](references/humans.md) |
| Clothing and hair | `garment`, then your own collars and pockets; strands or cards | [cloth-and-hair.md](references/cloth-and-hair.md) |
| Manufactured: prop, furniture, machine, building, environment piece | procedural script with real dimensions | [hard-surface.md](references/hard-surface.md) |
| Creature, plant, rock, food, statue | sculpted volume or image-to-3D as a shape source, then clean topology and bake | [organic.md](references/organic.md) |
| A CC0 or owned asset already fits | reuse it and fix only what fails | [routes.md](references/routes.md) |

Read [routes.md](references/routes.md) as well before using any outside mesh,
texture, model or AI tool: it has the licence traps. Read
[blender.md](references/blender.md) before writing `bpy` code.

## When it stalls

The stall rule: two rounds in a row without a gain above the noise. Then change
level, in this order - the parameters (can they express the fix at all?), the
camera and pose, the input (sharper crop, corrected points, another view), the
route. When all four are spent, stop, keep the best version, and report what is open.

| Symptom | Look at |
|---|---|
| Right from the front, wrong in profile | lens or distance; one view does not fix depth |
| Every feature is off the same way | camera or pose, not shape |
| Outline matches, likeness does not | `compare --face` ratios, then brow, midface and jaw in `clay` |
| Good in `clay`, bad in `studio` | colour, roughness or normal map: compare with `flat` |
| Good in `studio`, plastic in `beauty` | missing bevels, uniform roughness, no fine relief, wrong scattering scale |
| `search` sticks on a range limit | the range, or a form the script cannot make |
| Looks fine, fails after export | the exported file: `bake` procedural shaders, apply scale |
