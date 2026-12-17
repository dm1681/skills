"""Check every outside input of a model against the project's intended use.

sources.json: [{"name": "base body", "source": "MPFB 2.0.16 core", "licence": "CC0-1.0", "url": "...", "covers": "mesh, targets, rig",
                "parts": [{"name": "...", "licence": "..."}], "credit": "text to ship, when the licence asks for it"}]
List code, weights, training topology, textures and reference images as separate parts when their terms differ.
"""
import argparse
import json
import re
import sys
from pathlib import Path

# Only these titles pass without a question, as the whole text of the field or as a list of them. Anything else, a clause
# behind a known name included, goes to a person: a pattern for what is forbidden would always miss the next wording.
LIC, VER = r"(?: licen[cs]e)?", r"(?: v| version| \|? ?version)?"
TITLE = "(?:the )?(?:" + "|".join((
    r"(?:cc ?0|cc zero)(?: 1(?:\.0)?)?(?: universal)?(?: cc ?0 1\.0)?(?: public domain dedication)?",
    r"(?:public domain|pd)(?: mark)?(?: 1\.0)?(?: dedication)?",
    rf"cc by(?: [1-4](?:\.\d)?)?(?: (?:international|intl|unported|generic|us|uk|au|ca|de|fr|nl|es|it|jp|nz|at|ch|pl|br|cz|dk|se))?{LIC}(?: deed)?",
    rf"mit(?: 0)?{LIC}", rf"apache(?: software)?{LIC}{VER}(?: 2(?:\.0)?)?{LIC}",
    rf"(?:new |modified |simplified |revised )?bsd(?: [023] clause)?(?: (?:new|revised|simplified|new \| revised))?{LIC}",
    rf"isc{LIC}", rf"zlib{LIC}", rf"unlicense{LIC}", rf"(?:sil )?(?:ofl|open font licen[cs]e){VER}(?: 1\.1)?",
    r"(?:my |our )?own ?work(?: by(?: the)? user)?", r"self ?made(?: by(?: the)? user)?", r"user ?owned")) + ")"
NONE = r"(?:no|none|n \|? ?a|na|nil|null|tbd|unknown|unlicen[cs]ed|unstated|unspecified|missing|(?:no|unknown|missing)(?: \w+)? licen[cs]e.*|licen[cs]e (?:unknown|missing|not .*)|not (?:known|stated|given|specified|found|available|applicable))"
CREDIT = r"(?<![a-z])cc.?by"
SHARE = r"(by-?(?:nc-?)?sa|gpl|agpl|lgpl|share.?alike)"
NO = r"((?<![a-z])nc(?![a-z])|by.?nc|non.?commercial|research.(?:use|only|purposes)|not.for.commercial|no.commercial|evaluation.only|(?:academic|personal|private|editorial|educational).(?:use|only|purposes|research)|(?<![a-z0-9])nd(?![a-z])|by.?nd)"
KNOWN = {  # name fragment: what is easy to miss (checked 2026-12; read the source again before shipping)
    "trellis.2": "stock pipeline.json loads briaai/RMBG-2.0 (non-commercial weights); pass an image that already has alpha and confirm that model is never loaded. Its setup also installs nvdiffrast and nvdiffrec, whose licences are non-commercial: do not use its textured-mesh export with them in paid work.",
    "trellis": "by its README some of its submodules have licences of their own, the rasterisers among them: read each one you run.",
    "tripo sg": "stock inference script downloads briaai/RMBG-1.4, which needs a paid agreement for commercial use; supply your own matte and skip it.",
    "rmbg": "briaai weights need a commercial agreement.",
    "nvdiffrec": "non-commercial: research or evaluation only, the copy TRELLIS.2 installs included.",
    "nvdiffrast": "non-commercial licence; DRTK is MIT.",
    "moge 2": "only the code is MIT: the pretrained weights are CC BY-NC-SA 4.0.",
    "moge": "by their model cards the weights of MoGe-1 are MIT and those of MoGe-2 CC BY-NC-SA 4.0: say which were used.",
    "birefnet v2": "its weights are MIT and also under the licence of DINOv3, their backbone: read that too.",
    "flame": "only FLAME 2023 Open is CC-BY-4.0, with content rules; every FLAME texture space is non-commercial.",
    "smpl": "SMPL, SMPL-X and their topologies are non-commercial without a licence from Meshcapade.",
    "deca": "non-commercial licence, and its face model is FLAME.",
    "pixel3dmm": "non-commercial licence, and its face model is FLAME.",
    "mica": "if this is MICA, the face reconstruction, and not the mineral: non-commercial, and its face model is FLAME.",
    "hunyuan3d": "community licence excludes the EU, UK and South Korea.",
    "sam 3d": "SAM licence: custom terms, with trade and military limits.",
    "sapiens": "v1 is non-commercial; Sapiens2 has a custom licence.",
    "character creator": "Reallusion content: the mesh, topology and rig stay theirs and may not be passed on or used to train AI.",
    "iclone": "Reallusion content: the mesh, topology and rig stay theirs and may not be passed on or used to train AI.",
    "insight face": "the pretrained face-identity weights are for non-commercial research only.",
    "arc face": "the usual pretrained weights are for non-commercial research only.",
    "cc5": "Reallusion content: the mesh, topology and rig stay theirs and may not be passed on or used to train AI.",
    "metahuman": "Epic terms restrict use; read the current MetaHuman licence for this project.",
}

# this project's rule, whatever the licence text says, and however the name is spelled; CC 4.0 is Creative Commons
BANNED = r"character[\s_.\-]*creator|(?<![a-z0-9])cc[\s_.\-]*(?:5(?:\.\d+)*|[34](?:\.[1-9]\d*)?)(?!\.?\d|[a-z])|(?<![a-z0-9])i(?:[_.\-]?clone|\s+clone(?=\s*\d|\s*$))|reallusion"
CC = KNOWN.pop("character creator")
NC = ("nvdiffrast", "nvdiffrec", "moge 2", "smpl", "insight face", "arc face", "rmbg", "deca", "pixel3dmm")  # non-commercial unless somebody holds a contract
del KNOWN["cc5"], KNOWN["iclone"]


def short(l):
    """Licence titles written out in full, in the short form that the rules below read."""
    l = re.sub(r"https?://(?:www\.)?creativecommons\.org/licenses/([a-z-]+)/(\d\.\d)(?:/[a-z]{2})?(?:/(?:deed|legalcode)(?:\.[a-z]{2})?)?/?(?=$|[\s,;)+&])", r" cc-\1-\2 ", l.lower())
    l = re.sub(r"https?://(?:www\.)?creativecommons\.org/publicdomain/zero/1\.0(?:/(?:deed|legalcode)(?:\.[a-z]{2})?)?/?(?=$|[\s,;)+&])", " cc0 ", l)
    l = re.sub(r"https?://[^\s,;)]+", " some-link ", l)  # unread terms, so a question
    l = re.sub(r"\bcommercial and (?:non-?commercial|personal) use|(?:non-?commercial|personal) and commercial use", "any use", l)
    l = re.sub(r"[\s_\-\u2010-\u2015\u2212]+", "-", l)  # "CC - BY", and dashes of any length
    for a, b in ((r"no-?deriv(ative|ation)?s?(-works?)?", "nd"), (r"non-?commercial", "nc"), (r"share-?alike", "sa"), (r"no-attribution(-required)?|attribution-(is-)?not-required", ""), (r"(?<![a-z])(creative-commons-|cc-)?attribution", "cc-by"), (r"(?<![a-z])creative-commons-(zero|0)", "cc0"), (r"(?<![a-z])creative-commons-", "cc-")):
        l = re.sub(a, b, l)
    return l


def titles(low):
    """The text as bare words, with | wherever two terms may meet."""
    l = re.sub(r"[+&;,/]|-(?:and|or|plus)-", " | ", low)
    l = " ".join(re.findall(r"\||[a-z]+|\d+(?:\.\d+)*", re.sub(r"(?<=[a-z])0(?![\d.])", " 0", re.sub(r"\bv(?=\d)", "v ", l))))
    return re.sub(r"^[| ]+|[| ]+$", "", re.sub(r"\|(?: \|)+", "|", l))


def every(s):
    yield s
    for p in s.get("parts") or []:
        yield from every(p)


a = argparse.ArgumentParser(prog="licences", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
a.add_argument("sources")
a.add_argument("--credits", help="write the attribution text here")
a = a.parse_args()
try:
    S = json.loads(Path(a.sources).read_text(encoding="utf-8"))
except Exception as e:
    print(json.dumps({"ok": False, "error": f"cannot read {a.sources}: {e}"}))
    sys.exit(2)
if isinstance(S, dict):
    S = S.get("sources") or ([S] if "name" in S else S.get("parts"))
if not isinstance(S, list) or not all(isinstance(s, dict) for s in S):
    print(json.dumps({"ok": False, "error": 'sources.json must be a list: [{"name": ..., "source": ..., "licence": ..., "credit": ..., "parts": [...]}]'}))
    sys.exit(2)
F, C = [], {}
for s in S:
    for x in every(s):
        n, l = x.get("name", "?"), str(x.get("licence") or x.get("license") or "").strip()
        low, txt = short(l), " ".join([n, l, *(str(x.get(k) or "") for k in ("source", "url", "file", "tool", "author", "credit", "covers"))]).lower()
        if x.get("credit"):
            C[x["credit"]] = 1  # parts carry their own credits
        add = lambda sev, m: F.append({"severity": sev, "name": n, "licence": l or None, "message": m})
        ask = "NOTE" if x.get("read") else "WARN"
        bare, lifted = titles(low), bool(x.get("grant"))
        odd = re.search(r"[^a-z0-9\s.,:;/+&()|_\-\u2010-\u2015\u2212]", l.lower())  # another script, a question mark, a star that points at a note
        known = lambda t: re.fullmatch(rf"{TITLE}(?: \| {TITLE})*", t) and not odd
        if not l or re.fullmatch(NONE, bare) or not re.search(r"\w", l):
            add("FAIL", "no licence recorded: treat as not allowed until read")
        elif re.search(NO, low) and x.get("grant") and not re.search(r"(?<![a-z0-9])nd(?![a-z])|by.?nd", low):
            add("NOTE", f"commercial use by separate permission: {x['grant']}")
        elif re.search(NO, low):
            nd = re.search(r"(?<![a-z0-9])nd(?![a-z])|by.?nd", low)
            add("FAIL", "allows no changed versions, so it cannot be part of a model" if nd else "does not allow commercial use")
        elif not re.search(SHARE, low) and not known(bare):
            add(ask, "custom licence, or more than a known title: a person has to read it for this use" + ("" if x.get("read") else '; then record "read": "<who, date>"'))
        if lifted and re.search(NO, low) and not known(re.sub(r"\b(?:nc|sa) ?", "", bare + " ").strip()):  # leave for commercial use says nothing of the rest
            add(ask, "the field says more than a Creative Commons title: a person has to read the rest")
        if re.search(SHARE, low):
            add(ask, "share-alike or copyleft: check what it means for the file you deliver (GPL on a tool does not reach its output; on an asset it does), and read whatever else the field says")
        if re.search(CREDIT, low) and not x.get("credit"):
            add("FAIL", "needs attribution: fill in `credit`")
        if re.search(BANNED, txt):
            add("FAIL", CC + " No field lifts this: leave the input out.")
        for k, v in KNOWN.items():
            if re.search(r"(?<![a-z0-9])" + r"[\s_.\-]*".join(re.findall(r"[a-z]+|\d\w*", k)) + r"(?!(?![sx](?![a-z]))[a-z])", txt):
                if x.get("grant" if k in NC else "read"):
                    add("NOTE", f"{v} Settled: {x['grant' if k in NC else 'read']}.")
                else:
                    add("FAIL" if k in NC else "WARN", v + (' Only with a commercial licence in hand: then set "grant": "<agreement, date>".' if k in NC else ' Set "read": "<who, date>" once checked.'))
if a.credits:
    Path(a.credits).write_text("\n".join(C) + "\n", encoding="utf-8")
bad = any(f["severity"] == "FAIL" for f in F)
print(json.dumps({"ok": not bad, "sources": len(S), "verdict": "FAIL" if bad else "WARN" if any(f["severity"] == "WARN" for f in F) else "PASS", "findings": F, "credits": len(C), "note": "a screening aid, not legal advice"}, ensure_ascii=False))
sys.exit(1 if bad else 0)
