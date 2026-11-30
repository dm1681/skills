"""The workspace: one folder per wrap, driven by its wrap.json.

wrap.json holds the inputs (paths and front axes), parameter overrides, values the
steps measured ("derived"), the outputs each step wrote, and a run log. Every step
reads and writes only inside the workspace, so a step can be re-run on its own after
a parameter change.

Distances in parameters are rig-frame metres or millimetres: both models are first
normalised the way the measurement renders do it (facing -Y, 1.75 m tall, feet on
z = 0), so "mm" means millimetres on a 1.75 m character.
"""
import datetime as dt
import json
import time
from pathlib import Path

# name: (default, step, documentation). README.md's parameter table mirrors this.
PARAMS = {
    # ---------------------------------------------------------------- label (target side)
    "skin_seed_z": ([0.12, 0.42], "label", "Rig z band(s) [lo, hi] (m) where the target shows bare skin; the skin colour model is learnt there. A list of bands is allowed."),
    "skin_chroma_tol": ([0.045, 0.12], "label", "Chromaticity distance (linear rgb / sum) from the skin median: below the first value clear skin, above the second never skin; between, skin unless dark (blush, lips, ears)."),
    "skin_warm_tol": (0.2, "label", "Chroma limit for warmer-than-skin variants (redder, not bluer: ear tips, fingertips, lips)."),
    "skin_dark_ratio": (0.35, "label", "Faces darker than this luminance ratio (to the skin median) and off the clear-skin chroma are not skin."),
    "skin_black_ratio": (0.10, "label", "Faces darker than this luminance ratio are never skin."),
    "skin_island_cm2": (3.0, "label", "Skin patches smaller than this inside non-skin (highlights on cloth or hair) join their surroundings."),
    "trim_hue": ([20.0, 70.0], "label", "Hue range (deg) of metallic trim (gold) among non-skin faces."),
    "trim_sat": (0.25, "label", "Min saturation of trim."),
    "trim_val": (0.35, "label", "Min value (brightness) of trim."),
    "trim_min_ratio": (0.5, "label", "Min luminance ratio (to the skin median) of trim: dark warm strokes (body hair) are not metal."),
    "min_component_cm2": (1.5, "label", "Non-skin patches smaller than this stay skin (nipples, moles, navel shading)."),
    "hair_cap_mm": (45.0, "label", "Without a hair mask: non-skin patches reaching this close to the top of the model are hair."),
    "hair_min_cm2": (25.0, "label", "Without a hair mask: other non-skin patches above the neck and outside the face features, larger than this, are hair (beards)."),
    "outfit_z": ([0.75, 1.48], "label", "Rig z range (m) of a garment patch's centroid; larger non-skin patches there are the outfit."),
    "outfit_min_cm2": (20.0, "label", "Min area of a garment patch; smaller non-skin patches are accessories."),
    "feature_grow": (1.7, "label", "Growth of the brow polygons about their centres (face features keep their paint; bushy brows need more)."),
    "eye_zone": ([1.8, 3.0, 1.3], "label", "Eye feature zone: the eye contour grown along the eye (lash wings), upward (lashes, lid paint) and downward. Paint outside it in the face oval (tear streaks) is removed."),
    "lip_grow": (1.08, "label", "Growth of the outer lip polygon (small: moustaches sit right above it)."),
    "oval_shrink": (0.97, "label", "Shrink of the face oval: target faces inside it are never hair."),
    "head_cam": ("auto", "label", "Head camera for landmark renders: 'auto' or {\"z\": m, \"pivot\": [x, y], \"distance\": m}."),
    # ---------------------------------------------------------------- regions (base side)
    "chest_above": (0.07, "align", "Chest band top: neck-front height plus this fraction of the torso (neck front to crotch)."),
    "chest_below": (0.33, "align", "Chest band bottom: armpit height minus this fraction of the torso."),
    "chest_x": (1.35, "align", "Chest band half-width as a multiple of the armpit's |x|."),
    "limb_axis_mm": ([300.0, 450.0], "align", "Distance window from the nail tips where the forearm/shin axis is measured (must lie above the wrist/ankle)."),
    "foot_region": ("ankle", "align", "Stiff foot region: 'ankle' (everything below the ankle) or a distance in mm from the toenails (stiff toes only, so a target with raised heels still shapes the heel)."),
    "limb_flare": (1.35, "align", "Walking from forearm/shin to the tips, the wrist/ankle is the narrowest slice before the radius grows past this factor of it (palm, heel)."),
    "ring_r": (0.16, "align", "Lid-margin ring: skin within (1 + this) eyeball radii of the eye centre, in front."),
    "pocket_r": (0.35, "align", "Eye pocket: skin within (1 + this) eyeball radii (no data pull)."),
    # ---------------------------------------------------------------- align
    "icp_thresholds_mm": ([60.0, 30.0, 15.0], "align", "Similarity-ICP correspondence distances, coarse to fine."),
    "icp_samples": ([200000, 400000], "align", "Surface samples on the base skin and the target skin."),
    # ---------------------------------------------------------------- fit
    "stages": ([[150, 80, 4], [90, 50, 4], [55, 30, 4], [35, 20, 4], [22, 12, 5], [15, 8, 5]], "fit", "[smoothness length mm, reach mm, iterations] per stage; stiffness alpha = length^4."),
    "data_labels": (["skin", "feature", "paint", "outfit", "accessory"], "fit", "Target labels the skin is fitted to."),
    "cloth_labels": (["outfit", "accessory"], "fit", "Data labels the skin sits under (moved inward by outfit_offset_mm, weighted by outfit_weight)."),
    "outfit_offset_mm": (2.5, "fit", "Garment targets are moved this far inward (skin sits under the cloth)."),
    "outfit_weight": (0.6, "fit", "Data weight of garment targets."),
    "attract_samples": (120000, "fit", "Target samples pulling the base into ears, fingers, folds."),
    "normal_agree": (0.4, "fit", "Min normal agreement (cos) for a correspondence."),
    "limb_stiff": (6.0, "fit", "Stiffness multiplier beyond the wrists and ankles (generated fingers are fused)."),
    "limb_data": (0.25, "fit", "Data weight beyond the wrists and ankles."),
    "limb_blend_mm": (20.0, "fit", "Ramp of the hand/foot stiffness above the wrist/ankle cut."),
    "chest_stiff": (1.0, "fit", "Stiffness multiplier in the chest band (raise it when a bra's cups and gore should not shape the chest)."),
    "presmooth": (0, "fit", "Taubin rounds smoothing the base's chest before the fit (removes folds a big-bust morph leaves); 0 = off."),
    "eye_stiff": ([25.0, 6.0], "fit", "Stiffness of the eye block: inner, outer."),
    "eye_stiff_r": ([1.76, 2.47], "fit", "Eye block radii (eyeball radii): inner, outer."),
    "eye_nodata_r": ([1.41, 2.12], "fit", "No data pull inside the first radius, weak (eye_data_weak) inside the second (eyeball radii)."),
    "eye_data_weak": (0.3, "fit", "Data weight in the weak eye ring."),
    "mouth_stiff": (8.0, "fit", "Stiffness of the mouth block."),
    "mouth_stiff_r": (0.75, "fit", "Mouth block radius (upper-teeth half-widths)."),
    "mouth_nodata_r": (0.61, "fit", "Weak data (mouth_data) inside this radius (upper-teeth half-widths)."),
    "mouth_data": (0.5, "fit", "Data weight inside the mouth's weak radius."),
    "face_blocks": ("with_marks", "fit", "When the eye and mouth blocks (and the eye-pocket data cut) apply: 'always', or 'with_marks' (only in the fit that uses landmarks)."),
    "mark_weight": (4e-4, "fit", "Weight of each landmark pair (about a few cm^2 of surface)."),
    "iris_keepout_mm": (12.0, "fit", "No attract samples this close to the target's painted iris centres."),
    "outside_pull": (True, "fit", "Pull skin that ends up outside the target volume back onto its skin."),
    # ---------------------------------------------------------------- landmarks
    "lmk_views": ([0, -25, 25], "landmarks", "Head view azimuths (deg) for landmark detection."),
    "lmk_res": (1024, "landmarks", "Landmark render resolution (px)."),
    "lmk_distance": (0.9, "landmarks", "Head camera distance (m, rig frame)."),
    "lmk_samples": (48, "landmarks", "Cycles samples for landmark renders."),
    "lmk_outlier_mm": (25.0, "landmarks", "Landmark pairs farther apart than this after the first fit are dropped."),
    "eye_shrink": (0.88, "landmarks", "Eye-contour targets move this fraction of the way from the painted iris centre (painted liner sits outside the lid margin)."),
    # ---------------------------------------------------------------- fair
    "fair_region": ("none", "fair", "'chest' to fair sharp creases in the chest band (bra-cup rims), or 'none'."),
    "fair_deg": (35.0, "fair", "Dihedral angle (deg) that seeds a crease."),
    "fair_rings": (2, "fair", "Vertex rings around the seeds that are re-solved."),
    # ---------------------------------------------------------------- write
    "keep": ("^Lash", "write", "Regex of extra base meshes kept in the naked output (CC_Base_* are always kept)."),
    "eye_stretch": ([0.85, 1.15], "write", "Clamp of the eyeball's socket-affine stretches around their median (a squeezed socket otherwise stretches the eye)."),
    "teeth_ball": (1.7, "write", "Teeth and tongue follow the similarity of the skin within this many upper-teeth half-widths."),
    # ---------------------------------------------------------------- bake
    "tex_size": (4096, "bake", "Skin texture size per UDIM tile (px)."),
    "ray_out_mm": (10.0, "bake", "Projection rays start this far outside the wrapped skin."),
    "ray_reach_mm": (12.0, "bake", "Accept target hits within this distance of the wrapped skin."),
    "project_under": (False, "bake", "Where hair or cloth hovers above the skin (first hit more than under_lift_mm outside it), project the target skin found beneath instead of filling."),
    "under_lift_mm": (3.0, "bake", "Height above the wrapped skin from which a covering hit counts as hovering."),
    "exclude_grow_mm": ({"hair": 4.0, "outfit": 4.0, "accessory": 4.0, "trim": 8.0, "paint": 2.0}, "bake", "Exclusion grows this far around each non-skin label (strap edges, trim ghosts)."),
    "feather_px": (24.0, "bake", "Feather between projected skin and filled skin (px at tex_size)."),
    "delight": (1.0, "bake", "Strength of the de-lighting (0 = off, 1 = remove the fitted AO/normal shading)."),
    "delight_clamp": ([0.75, 1.45], "bake", "Range of the de-lighting gain."),
    "delight_features_keep": (1.0, "bake", "How much face features (eyes, brows, lips, nostrils) are spared from de-lighting (1 = untouched: their darkness is the feature)."),
    "ao_rays": (48, "bake", "Rays per vertex for ambient occlusion."),
    "ao_ignore": (["hair"], "bake", "Target labels that do not occlude for the de-lighting AO (hair framing a face would brighten it; hairline shadow is handled as paint)."),
    "face_paint": ("remove", "bake", "'remove' paint inside the face oval outside the features (tear streaks, smudges), or 'keep' it."),
    "ao_reach_mm": (250.0, "bake", "Ambient-occlusion ray length."),
    "dark_drop": (0.22, "bake", "Texels this fraction darker than the local skin are paint or cast shadow, inside the face oval (outside features) and near hair or garments."),
    "shadow_blur_px": (10.0, "bake", "Blur (px at tex_size) of the luminance and chroma judged next to hair and cloth (broad shadow and bleeding, not fine strokes such as body hair)."),
    "paint_grow_px": (12, "bake", "Margin (px at tex_size) dropped around paint and shadow texels (their paler fringes)."),
    "paint_chroma": (0.05, "bake", "Near hair and garments, texels this far (chromaticity) from the local skin are colour bleeding (trim, hair) and are refilled."),
    "dark_reach_mm": (35.0, "bake", "How far from hair and garments dark texels count as cast shadow or ghosting."),
    "local_mm": (45.0, "bake", "Radius of the local skin reference (surface neighbourhood)."),
    "fill_extend_px": (96.0, "bake", "The projected skin's fine texture (pores, body hair) continues this far (px at tex_size) into filled areas, mirrored and fading, so a fill does not end in a hard line."),
    "fill_detail": (1.0, "bake", "Skin grain (base texture high-pass) added in filled areas."),
    "detail_gain": (0.35, "bake", "Skin grain added in projected areas (keeps filled and projected skin alike)."),
    "detail_sigma_px": (3.0, "bake", "Grain high-pass radius (px at tex_size)."),
    "detail_clip": (0.06, "bake", "Grain amplitude limit (log luminance)."),
    "seam_level": (True, "bake", "Match colour across UV seams and UDIM tile borders."),
    "seam_band_px": (24.0, "bake", "Texel-level seam match: along every welded UV seam and tile border, the colour step measured 1-4 texels inside each side is split between the sides at every texel of the edge, fully up to 4 texels in and fading out over this many (px at tex_size); 0 = vertex-level levelling only."),
    "seam_subd_glb": (None, "bake", "GLB of the untouched base at the deliverable's subdivision level (the `_rest.glb` that clean.py writes for the untouched base's level-2 export): the texel seam match runs again on its UV seams, which curve away from the cage's at finger webs and inner eye corners. Subdivided UVs depend on topology only, so one export serves every character on that base. None = off."),
    "seam_subd_band_px": (24.0, "bake", "seam_band_px of the subdivided seam pass."),
    "seam_subd_rounds": (3, "bake", "Rounds of the subdivided seam pass."),
    "graft_parts": (["hands", "feet", "eyes", "nose", "temples", "unseen"], "bake", "Parts that take the base's own skin, tone-matched, instead of the projection (before the seam pass): hands, feet (rigid base parts: painted finger and toe gaps never line up), eyes (lids and sockets; brow paint stays), nose (lower nose, nostrils), temples (side of the head, ears), unseen (skin the projection missed below the head: armpits, finger and toe webs), legs_back (backs of the legs, for invented detail there). [] = off."),
    "graft_textures": (None, "bake", "Folder with the untouched base's <tile>_Diffuse.png; None = the base GLB's own base-colour textures."),
    "graft_detail": (0.25, "bake", "Share of the base texture's fine detail kept in the graft (its painted knuckle and lid creases have no geometry under them)."),
    "graft_detail_sigma_px": (12.0, "bake", "Radius (px at 4096) separating the graft's fine detail from its colour."),
    "graft_brow_dark": (0.35, "bake", "eyes: texels darker than this share of the skin round the eye, above it, are brow paint and keep the projection."),
    "graft_unseen_rounds": (6, "bake", "unseen: neighbour-averaging rounds of the missed share (so both sides of a UV seam take the same weight)."),
    "graft_legs_back_deg": ([100.0, 135.0], "bake", "legs_back: full graft within the first angle from straight back, none beyond the second (deg)."),
    "iris": ("auto", "bake", "Iris colour: 'auto' (reference art, else the target's painted iris) or [r, g, b] sRGB."),
    "jpeg_quality": (95, "bake", "JPEG quality of the textures embedded in the GLB (PNG copies are written for the round trip)."),
    # ---------------------------------------------------------------- composite
    "dress_labels": (["hair", "outfit", "trim", "accessory"], "composite", "Target labels layered on top of the wrap."),
    "cloth_clearance_mm": (1.5, "composite", "In the dressed composite only, skin poking through the outfit or less than this under it is pushed inward (the naked base keeps the fitted shape); 0 = off."),
    "onto_align": ("head", "composite", "composite --onto: 'head' moves the dressing by the translation that fits the wrap's head skin onto the other model's (a CC5 export sits a centimetre or two off the wrap's world, and hair or a beard placed for the wrap then floats or sinks); 'none' places it as is."),
    "dress_min_cm2": (1.0, "composite", "Accessory and paint patches smaller than this never join the dressing."),
    "proud_mm": (1.5, "composite", "Accessory and paint patches join the dressing only when they stand this much higher off the wrapped skin than the target skin around them (gems, chains)."),
}

LABELS = {"skin": 0, "hair": 1, "feature": 2, "trim": 3, "outfit": 4, "accessory": 5, "paint": 6}
LABEL_NAMES = {v: k for k, v in LABELS.items()}


class Workspace:
    def __init__(self, root, create=False):
        self.root = Path(root).resolve()
        self.cfg_path = self.root / "wrap.json"
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
            self.cfg = {"version": 1, "inputs": {}, "params": {}, "derived": {}, "outputs": {}, "log": []}
        else:
            if not self.cfg_path.is_file():
                raise SystemExit(f"{self.cfg_path} not found: run `wrap.py init` first")
            self.cfg = json.loads(self.cfg_path.read_text())
        self._t0 = None

    # ---------------------------------------------------------------- access
    def p(self, *parts):
        out = self.root.joinpath(*parts)
        out.parent.mkdir(parents=True, exist_ok=True)
        return out

    def input(self, key, required=True):
        v = self.cfg["inputs"].get(key)
        if required and not v:
            raise SystemExit(f"wrap.json inputs.{key} is not set")
        return v

    def param(self, name):
        if name in self.cfg["params"]:
            return self.cfg["params"][name]
        return PARAMS[name][0]

    def derived(self, key, default=None):
        return self.cfg["derived"].get(key, default)

    def set_derived(self, key, value):
        self.cfg["derived"][key] = value

    def output(self, key):
        v = self.cfg["outputs"].get(key)
        if not v:
            raise SystemExit(f"wrap.json has no output '{key}': run the step that writes it first")
        return self.root / v

    def has_output(self, key):
        v = self.cfg["outputs"].get(key)
        return bool(v) and (self.root / v).exists()

    def set_output(self, key, path):
        self.cfg["outputs"][key] = str(Path(path).resolve().relative_to(self.root)).replace("\\", "/")

    def save(self):
        self.cfg_path.write_text(json.dumps(self.cfg, indent=1, default=_json_default))

    # ---------------------------------------------------------------- run log
    def begin(self, step):
        self._t0 = (step, time.time())
        print(f"[wrap] {step} ...", flush=True)

    def end(self, summary=None):
        step, t0 = self._t0
        sec = round(time.time() - t0, 1)
        self.cfg["log"].append({"step": step, "time": dt.datetime.now().isoformat(timespec="seconds"),
                                "seconds": sec, "summary": summary or {}})
        self.save()
        print(f"[wrap] {step} done in {sec:.0f} s", flush=True)


def _json_default(o):
    import numpy as np
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, Path):
        return str(o)
    raise TypeError(type(o))
