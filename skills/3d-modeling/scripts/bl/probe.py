"""Facts about the installed Blender, read live so nobody has to remember them."""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def sockets(node):
    out = {}
    for s in node.inputs:
        v = getattr(s, "default_value", None)
        try:
            v = list(v) if hasattr(v, "__len__") and not isinstance(v, str) else v
        except Exception:
            v = None
        out.setdefault(s.name if s.name not in out else s.identifier, {"type": s.type, "default": v, "identifier": s.identifier})
    return {"inputs": out, "outputs": [s.name if s.name == s.identifier else f"{s.name} ({s.identifier})" for s in node.outputs], "settings": props(node.bl_rna, node.bl_rna.base)}


def props(rna, skip=None):
    seen = set(p.identifier for p in skip.properties) if skip else set()
    r = {}
    for p in rna.properties:
        if p.identifier in seen or p.identifier == "rna_type":
            continue
        r[p.identifier] = [e.identifier for e in p.enum_items] if p.type == "ENUM" else p.type.lower()
    return r


def main():
    a = argparse.ArgumentParser(prog="probe")
    a.add_argument("--node", action="append", default=[], help="e.g. ShaderNodeBsdfPrincipled, GeometryNodeMeshToCurve")
    a.add_argument("--modifier", action="append", default=[], help="e.g. BEVEL")
    a.add_argument("--op", action="append", default=[], help="e.g. export_scene.gltf")
    a.add_argument("--type", action="append", default=[], help="bpy.types name, e.g. Mesh")
    a = a.parse_args(argv())
    r = {"blender": bpy.app.version_string, "python": sys.version.split()[0]}
    for n in a.node:
        if n.startswith(("GeometryNode", "FunctionNode")):
            t = bpy.data.node_groups.new("p", "GeometryNodeTree")
        else:
            t = bpy.data.node_groups.new("p", "ShaderNodeTree")
        try:
            r.setdefault("nodes", {})[n] = sockets(t.nodes.new(n))
        except RuntimeError as e:
            near = [x for x in dir(bpy.types) if n.lower()[-6:] in x.lower() and "Node" in x][:20]
            r.setdefault("nodes", {})[n] = {"error": str(e).strip(), "similar": near}
    for m in a.modifier:
        me = bpy.data.meshes.new("p")
        ob = bpy.data.objects.new("p", me)
        try:
            md = ob.modifiers.new("p", m)
            r.setdefault("modifiers", {})[m] = props(md.bl_rna, md.bl_rna.base)
        except TypeError:
            r.setdefault("modifiers", {})[m] = {"error": "no such type", "types": [e.identifier for e in bpy.types.Modifier.bl_rna.properties["type"].enum_items]}
    for o in a.op:
        mod, _, name = o.partition(".")
        try:
            r.setdefault("operators", {})[o] = props(getattr(getattr(bpy.ops, mod), name).get_rna_type())
        except Exception:
            r.setdefault("operators", {})[o] = {"error": "missing", "available": [x for x in dir(getattr(bpy.ops, mod, None)) if not x.startswith("_")][:80]}
    for t in a.type:
        ty = getattr(bpy.types, t, None)
        r.setdefault("types", {})[t] = props(ty.bl_rna) if ty else {"error": "missing"}
    if not (a.node or a.modifier or a.op or a.type):
        r["device"] = gpu()
        r["engines"] = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] + [x.bl_idname for x in bpy.types.RenderEngine.__subclasses__() if hasattr(x, "bl_idname")]
        try:  # the list is made at run time, and only the error names it
            bpy.context.scene.view_settings.view_transform = "?"
        except TypeError as e:
            r["view_transforms"] = [x for x in str(e).split("'") if x.strip(" ,()") and len(x) < 40 and x != "?"][0:]
        from human import find_mpfb
        try:
            r["mpfb"] = find_mpfb()
        except Exception as e:
            r["mpfb"] = f"unavailable: {e}"
        r["principled_inputs"] = list(sockets(bpy.data.node_groups.new("p", "ShaderNodeTree").nodes.new("ShaderNodeBsdfPrincipled"))["inputs"])
    result(r, ok=True)


guarded(main)
