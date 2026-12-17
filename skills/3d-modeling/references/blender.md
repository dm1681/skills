# Blender scripting facts

Most failed scripts call an API that has gone. Checked on Blender 5.1.2 only;
on another version trust `probe` over this table. For anything else ask the
program: `m3d probe --node ShaderNodeBsdfPrincipled`,
`--modifier BEVEL`, `--op export_scene.gltf`, `--type Mesh`.

## Changed names

| Old | Now |
|---|---|
| Principled `Specular`, `Subsurface`, `Transmission`, `Clearcoat`, `Sheen`, `Emission` | `Specular IOR Level`, `Subsurface Weight`, `Transmission Weight`, `Coat Weight`, `Sheen Weight`, `Emission Color` + `Emission Strength` (starts at 0) |
| `mesh.use_auto_smooth`, `calc_normals_split()` | gone: `bpy.ops.object.shade_auto_smooth()`, or `shade_smooth()` with sharp edges |
| `BLENDER_EEVEE_NEXT` | `BLENDER_EEVEE` |
| `bpy.ops.import_scene.obj`, `export_scene.obj` | `bpy.ops.wm.obj_import`, `wm.obj_export` |
| `action.fcurves` | layers, strips and channel bags; set `action_slot` beside `action` |
| `scene.node_tree` | `scene.compositing_node_group` |
| `bpy.ops.x({"active_object": ob})` | `with bpy.context.temp_override(active_object=ob, object=ob, selected_objects=[ob]):` |
| Musgrave texture node | gone: Noise with another `noise_type` |
| Noise output `Fac` | `Factor`; take `outputs[0]` |
| `armature.layers`, `object.face_maps` | bone collections; attributes |
| Boolean solver `FAST` | `FLOAT`, `EXACT`, `MANIFOLD` |
| `clamp_overlap` on a Bevel modifier | `use_clamp_overlap`; `bmesh.ops.bevel` and `bpy.ops.mesh.bevel` do take `clamp_overlap` |

The Mix node has several sockets called A, B and Factor: find them by
`identifier` (`A_Color`, `B_Color`, `Factor_Float`, `Result_Color`).
Find a node by `type`, not by its name: names are translated.

## Headless habits

- Prefer `bpy.data` and `bmesh`. Operators need a context, act on the selection
  and change it; set active and selected objects before each one.
- `bpy.context.view_layer.update()` after moving or parenting, before reading
  `matrix_world` or dimensions.
- Measure the evaluated object (`ob.evaluated_get(depsgraph)`): modifiers
  are absent from `ob.data`.
- After writing coordinates with `foreach_set`, call `me.update()` and
  `me.update_tag()`, or Cycles renders the old shape.
- `bm.faces.ensure_lookup_table()` after every change to a bmesh, and
  `bm.normal_update()` before using normals.
- Keep `bmesh` results by reference, not index. Indices move.
- `image.pixels` starts at the bottom row. Use `foreach_get` and `foreach_set`.
- Colours in node inputs are linear: convert a hex colour first.
- Blender is Z-up, faces look along -Y, and one unit is one metre.
- glTF import splits and reorders vertices. Where the order matters, pass
  `.npz` or `.blend`.
- Extensions such as MPFB are off in factory start: `m3d run --addon
  bl_ext.user_default.mpfb`, or `bl_ext.blender_org.mpfb` when it came from the
  online repository. `human` finds either.
- Cycles needs its device enabled in preferences, or it renders on the CPU
  without a word. `shots` does this.

## Work without waiting

- Loop in one process: `search` scores 10-25 builds a second on a simple
  object, while a new Blender takes seconds to start.
- Cheap checks first: `lint` before `shots`, 480 px before 2K.
- Keep modifiers live until export; they are parameters too.

## When a script fails

Read the returned `line`, `hints` and `closest`, repair that call, and run
again. If the same step fails twice, get the facts from `probe` before the
third try.
