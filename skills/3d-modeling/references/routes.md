# Choosing a route, and what you may use

## Rules of choice

- **Can it be described in under about 50 dimensions?** Then script it. AI
  mesh generators tend to round off edges, bend flats and break symmetry.
- **Is it irregular, with no base?** Then get volume from a sculpt script, a
  scan or an image-to-3D tool, and treat it as a **shape source**: wrap or
  retopologise it, bake its detail, and discard the mesh.
- **Does a CC0 asset exist?** For rocks, bark, ground, bolts, fabric and HDRIs,
  a scan beats anything you will model. Ask before downloading.
- Try the cheapest route that can express the subject first, and write the
  fallback down.

A wrapped base can be no closer to the person than the mesh it was wrapped
onto. Spend the effort on the input picture (one sharp, evenly lit subject on a
plain background, with your own matte as alpha) before trying more seeds.

## Licences

A licence is a stack: code, weights, training topology, textures, helper
models and reference pictures each have their own. List each as a `parts` entry
in `sources.json`, then run `m3d licences`. Read the source again before
shipping; this table was checked in December 2026.

```json
[{"name": "base body", "source": "MPFB core", "licence": "CC0-1.0", "url": "...", "covers": "mesh, targets, rig"},
 {"name": "oak bark", "source": "ambientCG", "licence": "CC0-1.0", "url": "..."},
 {"name": "front photo", "source": "supplied by the user", "licence": "permission of the sitter and the photographer", "covers": "reference only", "read": "the user, 2026-12-15",
  "parts": [{"name": "matte", "licence": "own work"}]}]
```

"Reference only" lets you look and measure. Pixels that go into a texture (`project`, a cut-out leaf, a scan) need a
permission that says so: ask for it, and write it in `covers`.

Add `"credit"` where the licence asks for one, in each part by itself: a pack's credit does not cover
its parts. Commissioned work needs its contract read: who may use it, and for what. `licences` demands it for CC BY; that MIT, Apache
and BSD files travel with their notice is for you to see to. It passes known titles only, alone
or in a list: write the licence in the field and remarks elsewhere. A WARN is
an open question for the user, not a pass: settle it and record in `"read"` who decided and when. `read` lifts no ban. Where a ban has been lifted by contract, name the agreement in `"grant"`.

| Use | Terms |
|---|---|
| MakeHuman / MPFB base, targets and rigs, and what you make from them | CC0, so no condition on your model (the add-on's code is GPL-3, which does not reach its output) |
| MPFB community packs | each its own: Skins 01-03, Eyelashes 01, Eyebrows 01, Hair 01 and the Nose, Ears, Cheek, Arms and Hands targets are CC0; Hair 02/03 and Eye materials 03 are CC-BY |
| `scripts/data/face_landmarks.npz` in this skill | measured for it on its own renders of MPFB heads; only the point numbering is MediaPipe's (Apache-2.0). Nothing of it ends up in your model |
| GNM Head (github.com/google/GNM), MHR, Anny | Apache-2.0; Anny's optional `smplx` topology is non-commercial |
| ICT-FaceKit light | MIT |
| FLAME 2023 Open | CC-BY-4.0 with content rules; other FLAME versions and every FLAME texture space are non-commercial |
| TRELLIS.2, TripoSG | MIT themselves, but **their stock scripts load RMBG background-removal weights that are non-commercial**: supply an image with alpha and confirm RMBG is never loaded. TRELLIS.2's setup also installs nvdiffrast and nvdiffrec, both non-commercial: no textured export through them in paid work |
| Hunyuan3D 2.1 | own licence, not for the EU, UK or South Korea |
| SAM 3D, Sapiens2 | own licences: read first |
| SMPL, SMPL-X, MICA, DECA, Pixel3DMM, nvdiffrast, nvdiffrec | non-commercial |
| InsightFace / ArcFace weights | non-commercial research: not even as a likeness score in paid work |
| Character Creator, iClone | the mesh, topology and rig stay Reallusion's |
| Poly Haven, ambientCG | CC0 |
| Instant Meshes, QuadriFlow, DRTK, UniRig, BiRefNet | BSD or MIT; BiRefNet-V2 also falls under the licence of DINOv3 |
| MoGe (lens and depth from one picture) | code MIT; weights by their model cards: MoGe-1 MIT, MoGe-2 CC BY-NC-SA 4.0, so not in paid work |

A photo of a real person needs that person's agreement as well as the
photographer's. A celebrity or brand likeness is the user's decision: say so.

Tested here: the human base, the fitting tools, garments, strands, cards and
baking. Not tested here: every AI mesh generator and statistical head above.
