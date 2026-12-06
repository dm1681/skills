"""wrapkit: the GLB stage of the base-mesh wrap (see ../README.md).

A Character Creator base mesh (clean topology, rig, face blendshapes, separate eyes,
teeth and lashes, UDIM skin tiles) is deformed non-rigidly onto a generated character
mesh (the likeness source), the generated colours are projected onto the base's skin
textures, and the generated hair and outfit are layered on top as one extra primitive.

The geometry helpers it builds on (meshkit, patchkit, bclient, blender_server) live in
the character-measurement skill's scripts folder; `use_cm()` puts that folder on
sys.path. Set CM_SCRIPTS to point somewhere else.
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
WRAP_DIR = HERE.parent


def cm_scripts():
    env = os.environ.get("CM_SCRIPTS")
    cands = [Path(env)] if env else []
    # skills/<character-builder>/scripts/wrap/wrapkit -> skills/character-measurement/scripts
    cands.append(HERE.parents[3] / "character-measurement" / "scripts")
    for c in cands:
        if (c / "meshkit.py").is_file():
            return c
    raise SystemExit("character-measurement scripts not found: set CM_SCRIPTS to the folder holding meshkit.py")


def use_cm():
    p = str(cm_scripts())
    if p not in sys.path:
        sys.path.append(p)      # appended: this package's own modules win any name clash
    return p
