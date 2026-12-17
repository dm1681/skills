"""What a picture file says about itself: which colours its numbers stand for, and which way up it is.
Only the standard library, as Blender's Python reads it too."""
import re
import struct
import zlib
from pathlib import Path


def chunks(b):
    """The chunks of a PNG but its pixels, {} for any other file."""
    i, C = 8, {}
    while b[:8] == b"\x89PNG\r\n\x1a\n" and i + 8 <= len(b):
        n, k = struct.unpack(">I4s", b[i:i + 8])
        if k != b"IDAT":
            C.setdefault(k, b[i + 8:i + 8 + n])
        i += 12 + n
    return C


def turn(path):
    """Orientation tag of a JPEG or PNG, 1 when it has none."""
    b = Path(path).read_bytes()
    i = b[:262144].find(b"Exif\0\0") if b[:2] == b"\xff\xd8" else -1
    t = b[i + 6:i + 65536] if i >= 0 else chunks(b).get(b"eXIf", b"")
    if t[:2] not in (b"II", b"MM"):
        return 1
    e = "little" if t[:2] == b"II" else "big"
    n = lambda o, k: int.from_bytes(t[o:o + k], e)
    d = n(4, 4)
    return next((n(d + 10 + 12 * k, 2) for k in range(n(d, 2)) if n(d + 2 + 12 * k, 2) == 0x112), 1)


def curve(p, o, x):
    """The tone curve at byte o of a profile: what share of full light the number x stands for."""
    s = lambda k: struct.unpack(">i", p[o + 12 + 4 * k:o + 16 + 4 * k])[0] / 65536
    if p[o:o + 4] == b"curv":
        n = struct.unpack(">I", p[o + 8:o + 12])[0]
        if n < 2:
            return x ** (struct.unpack(">H", p[o + 12:o + 14])[0] / 256) if n else x
        T = struct.unpack(f">{n}H", p[o + 12:o + 12 + 2 * n])
        i = min(int(x * (n - 1)), n - 2)
        return (T[i] + (T[i + 1] - T[i]) * (x * (n - 1) - i)) / 65535
    if p[o:o + 4] != b"para":
        return -1
    f = struct.unpack(">H", p[o + 8:o + 10])[0]
    if f > 4:
        return -1
    g, a, b, c, d, e, h = [s(k) if k < (1, 3, 4, 5, 7)[f] else 0 for k in range(7)]
    if f == 0:
        return x ** g
    if f < 3:
        return (a * x + b) ** g + c if a * x + b >= 0 else c
    return (a * x + b) ** g + e if x >= d else c * x + h


def profile(b):
    """The embedded ICC profile of a JPEG or PNG, b"" without one."""
    if b[:2] != b"\xff\xd8":
        C = chunks(b)
        return zlib.decompress(C[b"iCCP"].split(b"\0", 1)[1][1:]) if b"iCCP" in C else b""
    i, parts = 2, {}
    while b[:2] == b"\xff\xd8" and i + 4 <= len(b) and b[i] == 255 and b[i + 1] not in (0xDA, 0xD9):
        n = struct.unpack(">H", b[i + 2:i + 4])[0]
        if b[i + 1] == 0xE2 and b[i + 4:i + 16] == b"ICC_PROFILE\0":
            parts[b[i + 16]] = b[i + 18:i + 2 + n]
        i += 2 + n
    return b"".join(parts[k] for k in sorted(parts))


def not_srgb(path):
    """None when the numbers are sRGB or say nothing else; otherwise what they are."""
    b = Path(path).read_bytes()
    if b[:2] != b"\xff\xd8" and b[:8] != b"\x89PNG\r\n\x1a\n":
        return "not known, as only JPEG and PNG files are read here for their profile and their way up"
    p = profile(b)
    if not p:
        C = chunks(b)
        if b"cICP" in C:  # primaries and curve by number: 1 and 13 are sRGB's
            return None if C[b"cICP"][:2] in (b"\x01\x0d", b"\x02\x02") else "not sRGB's, by the cICP chunk"
        if b"gAMA" in C and b"sRGB" not in C and abs(struct.unpack(">I", C[b"gAMA"])[0] / 45455 - 1) > .05:
            return f"of gamma {1e5 / max(struct.unpack('>I', C[b'gAMA'])[0], 1):.2g}, by the gAMA chunk"
        adobe = b[:2] == b"\xff\xd8" and re.search(rb"\x00\x01\x00\x02\x00\x00\x00\x04R03\x00|\x01\x00\x02\x00\x04\x00\x00\x00R03\x00", b[:131072])
        return "Adobe RGB, by its EXIF data" if adobe else None
    return named(p)


def named(p):
    """What an ICC profile says of the numbers: None for sRGB, or grey with sRGB's curve."""
    T = {p[k:k + 4]: struct.unpack(">II", p[k + 4:k + 12]) for k in range(132, 132 + 12 * struct.unpack(">I", p[128:132])[0], 12)}
    d = p[T[b"desc"][0]:sum(T[b"desc"])] if b"desc" in T else b""
    if d[:4] == b"mluc" and len(d) >= 28:  # the name in many languages: the first one
        n, o = struct.unpack(">II", d[20:28])
        name = d[o:o + n].decode("utf-16-be", "replace")
    else:
        name = d[12:].split(b"\0")[0].decode("latin-1")
    name = name.strip() or "an unnamed profile"
    want = {b"rXYZ": (.4361, .2225, .0139), b"gXYZ": (.3851, .7169, .0971), b"bXYZ": (.1431, .0606, .7139)}
    bent = lambda k: k not in T or any(abs(curve(p, T[k][0], x) - ((x + .055) / 1.055) ** 2.4) > .015 for x in (.1, .25, .5, .75, .9))
    if p[16:20] == b"GRAY":
        return f"{name}, whose tone curve is not sRGB's" if bent(b"kTRC") else None
    if not all(k in T for k in want):
        return name
    got = {k: [x / 65536 for x in struct.unpack(">3i", p[T[k][0] + 8:T[k][0] + 20])] for k in want}
    if any(abs(x - y) >= .012 for k in want for x, y in zip(got[k], want[k])):
        return name
    # the same primaries with another curve: a linear render, say
    return f"{name}, whose tone curve is not sRGB's" if any(map(bent, (b"rTRC", b"gTRC", b"bTRC"))) else None


def refuse(path):
    n = not_srgb(path)
    return f"the colours of {path} are {n}, and would be read as sRGB without a word: make a copy with `m3d camera srgb {Path(path).name} --out NAME.png`, and use it everywhere in its place" if n else None
