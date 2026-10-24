"""Repair the materials of a Tripo-rigged GLB from the GLB it was rigged from.

  python fix_rig_materials.py RIGGED.glb SOURCE.glb OUT.glb
  python fix_rig_materials.py RIGGED.glb --drop-normal OUT.glb

Tripo's rig and retarget outputs (checked October 2026) put the base-colour image
into the normal-map slot and drop the metallic-roughness map. Lit renders then
come out dark and blotchy, and every likeness score is ruined; an unlit preview
hides the fault. The UVs are unchanged, so this copies the source model's normal
and metallic-roughness images (and their factors) back into each material of the
same name. Without a source, --drop-normal removes the broken normal map instead.
Standard library only. Prints one JSON object.
"""
import json
import struct
import sys

GLB, JSON_CHUNK, BIN_CHUNK = 0x46546C67, 0x4E4F534A, 0x004E4942


def read_glb(path):
    data = open(path, "rb").read()
    magic, _, _ = struct.unpack_from("<III", data, 0)
    if magic != GLB:
        raise SystemExit(f"{path}: not a GLB")
    n, kind = struct.unpack_from("<II", data, 12)
    gltf = json.loads(data[20:20 + n])
    binary = b""
    if 20 + n < len(data):
        bn, bkind = struct.unpack_from("<II", data, 20 + n)
        if bkind == BIN_CHUNK:
            binary = data[28 + n:28 + n + bn]
    return gltf, bytearray(binary)


def write_glb(path, gltf, binary):
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    binary = bytes(binary) + b"\0" * (-len(binary) % 4)
    total = 12 + 8 + len(js) + 8 + len(binary)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", GLB, 2, total))
        f.write(struct.pack("<II", len(js), JSON_CHUNK) + js)
        f.write(struct.pack("<II", len(binary), BIN_CHUNK) + binary)


def image_bytes(gltf, binary, texture_index):
    image = gltf["images"][gltf["textures"][texture_index]["source"]]
    view = gltf["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    return bytes(binary[start:start + view["byteLength"]]), image.get("mimeType", "image/png"), image.get("name")


def add_texture(gltf, binary, raw, mime, name):
    while len(binary) % 4:
        binary.append(0)
    gltf.setdefault("bufferViews", []).append({"buffer": 0, "byteOffset": len(binary), "byteLength": len(raw)})
    binary.extend(raw)
    gltf.setdefault("images", []).append({"bufferView": len(gltf["bufferViews"]) - 1, "mimeType": mime,
                                          "name": f"{name}_restored"})
    texture = {"source": len(gltf["images"]) - 1}
    if gltf.get("samplers"):
        texture["sampler"] = 0
    gltf.setdefault("textures", []).append(texture)
    gltf["buffers"][0]["byteLength"] = len(binary)
    return len(gltf["textures"]) - 1


def main():
    args = sys.argv[1:]
    if len(args) != 3:
        raise SystemExit(__doc__)
    rigged_path, source, out = args
    gltf, binary = read_glb(rigged_path)
    report = {"out": out, "materials": []}
    if source == "--drop-normal":
        for m in gltf.get("materials", []):
            m.pop("normalTexture", None)
            report["materials"].append({"name": m.get("name"), "normal": "dropped"})
    else:
        src, src_bin = read_glb(source)
        by_name = {m.get("name"): m for m in src.get("materials", [])}
        for m in gltf.get("materials", []):
            s = by_name.get(m.get("name")) or (src["materials"][0] if len(src.get("materials", [])) == 1 else None)
            entry = {"name": m.get("name")}
            if s is None:
                m.pop("normalTexture", None)
                entry["normal"] = "dropped (no source material of that name)"
            else:
                if "normalTexture" in s:
                    tex = add_texture(gltf, binary, *image_bytes(src, src_bin, s["normalTexture"]["index"]))
                    m["normalTexture"] = {"index": tex, **({"scale": s["normalTexture"]["scale"]}
                                                           if "scale" in s["normalTexture"] else {})}
                    entry["normal"] = "restored"
                else:
                    m.pop("normalTexture", None)
                    entry["normal"] = "dropped (source has none)"
                spbr, pbr = s.get("pbrMetallicRoughness", {}), m.setdefault("pbrMetallicRoughness", {})
                if "metallicRoughnessTexture" in spbr:
                    pbr["metallicRoughnessTexture"] = {
                        "index": add_texture(gltf, binary, *image_bytes(src, src_bin, spbr["metallicRoughnessTexture"]["index"]))}
                    entry["metallic_roughness"] = "restored"
                for key in ("metallicFactor", "roughnessFactor"):
                    if key in spbr:
                        pbr[key] = spbr[key]
            report["materials"].append(entry)
    write_glb(out, gltf, binary)
    print(json.dumps(report))


if __name__ == "__main__":
    main()
