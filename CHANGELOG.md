# Changelog

All notable changes to this repository are documented here. Versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Global instructions gain a "Model routing" section: which work earns the
  strongest model (design, root-cause debugging, independent review,
  open-ended work), which stays on the default, how a session flags a
  Fable-candidate step before starting it, and tagging plan steps by model.

- New `council` skill: an agent writes one self-contained brief and
  `scripts/council.py` puts it to Codex (`gpt-6.2-astra`, `xhigh`, falling
  back to `gpt-6-astra` only when the server refuses the model), Claude
  (`claude-fable-5-2`, `xhigh`) and Gemini (`gemini-4-neon-xhigh`) in
  parallel, each read-only, then the agent weighs agreement and dissent and
  verifies what it acts on. The Gemini seat runs Antigravity CLI (`agy`)
  signed in with a personal Google AI Pro or Ultra account, because Gemini
  CLI's Google sign-in stopped serving those accounts on 2026-06-18. It drops
  every Gemini and Google key from its environment, so nothing is billed per
  call, and is read-only through one-session permission rules. A failed seat
  is reported with the CLI's error line and what to do (update, sign in, or
  wait out a quota), and a CLI in `~/.local/bin` or `~/.npm-global/bin` is
  found off `PATH`.
  A seat cannot convene a council of its own. No seat runs inside the
  repository it reviews: each starts in an empty temp folder and is granted
  the repository for reading, so a repository's own settings, hooks, MCP
  servers and folder trust never load. It is a personal skill: the work
  profile skips it by default and refuses it when named.

- `--agent gemini` and `--agent antigravity`, both installing into the shared
  `.agents/skills` roots where Codex, Cursor and Copilot do. Gemini CLI reads
  them natively. Antigravity reads the workspace one natively, but at user
  scope only once `~/.agents/skills` is registered as an Antigravity skill
  source (its native global root is `~/.gemini/config/skills`). `all` still
  writes two roots. Graphify maps both to its own platforms; `--rea` refuses
  them until a client ID is confirmed.

- New `linear-tracking` skill: the procedure for work tracked in Linear
  (status synchronization, resume, claim, track, handoff, the state and label
  table, and the fallback when Linear cannot be reached). The text moved out of
  `global/AGENTS.md`, where every session loaded all of it; the global file
  keeps how to name an issue, self-contained writing, three status rules and a
  pointer to the skill. A machine that installs the global instructions should
  install this skill too.

- `character-builder`: `scripts/wrap/` is the mesh side of the clean-base route:
  it wraps a rig-ready base onto a generated model, with regions taken from the
  base's own topology, heuristic target labels, landmark pairs from MediaPipe,
  and a clean texture bake (iris colour from the reference art, skin under
  garments and hair filled from neighbouring skin, face paint and shadow bleed
  masked out, ambient-occlusion de-lighting, seamless tile borders). It ran on
  two very different characters without parameter changes.
- `character-measurement`: `clean.py` checks that a character is clean at close
  range: holes, cracks, faceting, normals, self-intersections, blobs, tile and
  UV seams, padding bleed, baked lighting, JPEG blocking, texel density and
  materials, plus screen detectors on locked close-up renders (spurious painted
  edges, foreign colour, streaks). Thresholds are physical at a stated viewing
  scale; `selftest` injects synthetic defects. Findings that need judgement go
  to a reviewer agent with the rubric in `references/clean.md`; `--prev`
  reports removed, persisting and new findings.
- `character-builder`: `scripts/cc5/` drives Character Creator 5 unattended (a
  launcher through an interactive scheduled task, a memory watchdog, the
  recovery prompt, relaunch between export and shaping sessions) and runs the
  CC5 side of the clean-base route: base export with key, morph import, iris
  colour, neutral skin normals, posed readback and a level-1 Unity FBX with
  bone scale reset.
- New `character-builder` skill (personal): builds a 3D character from
  reference art without supervision. It writes a brief from the project's
  defaults instead of asking, chooses a route by deliverable, generates,
  measures with `character-measurement`, improves the largest gap first, rigs
  and animates, and stops only at `DONE`, `STOPPED` or `WAITING`, so a `/goal`
  ends cleanly. `report.py` writes milestone sheets and `status.md`;
  `preview.py` renders animation frames and a turntable in Blender and checks
  that the animation moves and the bones map to a humanoid.
  `fix_rig_materials.py` repairs Tripo's rig output, which puts the colour map
  in the normal-map slot and drops metallic-roughness; `export_fbx.py` writes
  the engine FBX from the repaired GLB.
- `character-measurement` 0.6.0: `tripo.py rig-check`, `rig` and `retarget`
  (Tripo V3 auto-rig and animation presets, Unity skeleton by default); the
  2008 hint says an identical resubmission sometimes passes. Merges the
  shape-edit harness, the patch contract and `fit.py` into one version.
- New `character-measurement` skill (personal): gates each stage of a 3D
  character (generated, cleanup, texture, rig) against its reference art.
  `gate.py` renders locked shots through Blender (camera solved onto the
  reference silhouette, head framing from body keypoints, 45-degree quarter
  views), scores silhouette IoU, proportions, face likeness in tiers (full-body
  scale and head scale) and before/after LPIPS regressions against a noise floor
  measured per run, and records verdicts with evidence. Calibration uses 2D
  reference art only; metrics it cannot separate stay report-only, and shape
  pass lines are user tolerances. Includes specialist-agent briefs and a
  Workflow template that runs one pipeline stage per run, with a face
  tournament (parallel candidates, best kept only if it beats noise), parallel
  waves for specialists with disjoint files, three-lens verification of a
  pass, and per-agent model/effort overrides. `tripo.py` generates meshes
  through the Tripo API (V3, image or multiview input), downloads them before
  their URLs expire, and records provenance (input hashes, parameters, seeds,
  credits); `gate.py run --front-axis` covers its X-forward exports.
  A shape-edit harness cuts the agent's inner loop from minutes to seconds:
  - `check.py`: render-free, differential pass lines.
  - `blender_server.py`: a resident Blender with gate-camera renders and
    visibility queries.
  - `face_screen.py`: a footprint test plus a paired tier-1 score. It matched
    the full gate on a real pair: 0.1241 vs 0.1242.
  - `sweep.py`: one parameterised edit, many variants, one contact sheet.
  The gate also reuses the previous stage's head framing, so a face edit no
  longer moves the head cameras, and full-body back renders no longer
  overwrite the front camera's sidecar.
  A patch contract handles topology repair (`patch.py`, `patchkit.py`):
  - `select` declares the faces to rebuild with a recipe (chart regions, the
    gate cameras' visible back faces, floods, height, colour and thickness
    filters) and reports whether the rim projects cleanly.
  - `fill` deletes them and rebuilds the region as a height field over a
    cylinder or plane, or as a 3D hole fill. It fairs the fill with the kept
    one-ring, optionally pulls it onto a target surface, and re-bakes texture
    into its own primitive and material.
  - `sweep` ranks fill variants with gate-camera crops and the face screen.
  - Outside the patch every byte stays identical. `check.py --patch` verifies
    this, judging openings, creases and slivers on the position-welded mesh.
  - On a real character it removed two temple shards: visible back-face pixels
    fell from 3,305 to 868, the face screen held, and the contract passed.
  - `stitch` joins a separately generated part (a torso, an arm) onto the
    character at seam planes. It cuts the part exactly, removes the replaced
    region with a smoothed rim, and bridges the rims with faired, texture-blended
    bands.


- `character-measurement`: `fit.py` deforms one region of a textured GLB
  toward the reference art by differentiable rendering, through the gate's own
  cameras. It uses DRTK (MIT, built into the script's environment on first use)
  by default, with nvdiffrast as a research-only comparison. Large Steps keeps
  the vertices outside the region fixed in the solve. The losses are
  silhouette, mesh-anchored keypoints and optional DAViD normals, balanced per
  term, with a fold guard. Topology, UVs, indices and textures stay
  byte-identical, and a byte audit proves it. One view is held out, and the
  log hands the gate its regression command. `references/fitting.md` covers
  use, licences and measured limits.

- `--rea` and a dashboard row for [REA](https://github.com/morluto/rea), an
  external tool. It runs REA's own setup (`npx -y rea-agents@6.4.0 setup`),
  which registers REA's MCP server and installs its `reverse-engineer-anything`
  skill. The skill is not vendored because it changes with every release.
  It is machine-wide only, never installs Hopper, and is refused on the work
  profile through the new `ExternalTool.personal` flag. See `docs/rea.md`.

### Changed

- `ponytail` re-synced to upstream v5.1.0 (commit
  `9cc65d03aa2da1db7121b912d03596409ee340b8`). Upstream rewrote the core
  skill: a "before you write" scope pass, a six-step smallest-complete-change
  order replacing the seven-rung ladder, a closing line on what was skipped
  or unchecked, and `shortcut:` replacing `ponytail:` as the code-comment
  marker for known limits. LICENSE is unchanged; pin and hash updated.
- `--pstack` now installs pstack 0.15.46 (cursor/plugins commit
  `7a583913eb1b8d1a0ee76753d1a2cf072e7b54f9`), up from 0.14.1. That is 58
  skills instead of 44, with none removed: `correct`, `sharpen`,
  `in-your-own-words`, `ketchup`, `ketchup-video`, `poteto-help`,
  `benchmark-checklist`, `make-bot-ui`, `statechart`,
  `create-formal-verification-skill`, `maintain-formal-verification-skill`
  and three more `principle-*` skills. 57 of the 58 now install hidden from
  the model; only `setup-pstack` stays visible.

### Fixed

- The dashboard and `skills status` no longer crash over SSH on Windows with
  `WinError 448` ("untrusted mount point"). OpenSSH for Windows runs sessions
  under Redirection Guard, which refuses to follow a symlink or junction that
  a non-administrator created. Presence checks now read the link itself
  (`install.occupied`), and every read of an installed skill's contents goes
  to the link's target (`install.followed`). Agents started over SSH still
  cannot load link-mode installs; use copy mode on machines you reach that way.

## [11.0.0] - 2026-10-05

- Diagram pages: fewer arrow crossings. Other arrows are soft obstacles to
  the router: crossing one costs as much as a 40-cell detour and running on
  top of one costs 12 per cell, so an arrow goes round when the detour is
  short and crosses once when it is not. Every arrow is then re-routed against
  all the others (rip-up and re-route), so early arrows are not stuck with
  choices made before the rest existed. On the two demo diagrams crossings
  fell from 3 to 1 and 4 to 0, at 10–23% more arrow length. (Reordering
  container columns was tried as well and dropped: it did not help.) The
  search reuses its buffers and heap instead of allocating per arrow, and a
  drag routes in one quick pass per frame (4–10 ms on the demos) with the
  full passes once on drop.
- Diagram pages: nothing overlaps. Containers are solid: a dragged or
  nudged container keeps at least 12px from every other, sliding along an
  obstacle or stopping short of it, and saved positions are re-checked on
  load so a stale layout cannot overlap either.
- Diagram pages: arrow labels are never covered. They are drawn in their own
  layer above nodes and container headers, and placement scores spots along
  each arrow: overlapping a node, a header or another label is avoided
  whenever any spot allows, covering another arrow or straddling a container
  border is discouraged, and
  the label stays as near the middle as that permits. Labels on shorter
  arrows choose first. Hover, highlighting and dimming follow the label.
- Diagram pages: arrows are routed orthogonally around obstacles. A* on a
  coarse grid treats every node and container header (plus a margin) as
  blocked, charges for each bend and for sharing cells with earlier arrows,
  and draws right angles with rounded corners, so no arrow passes over or
  under a node. Labels slide along their arrow to the first spot clear of
  nodes and other labels. Moving a container re-routes every arrow, coalesced
  to one pass per frame (about 9 ms for 14 arrows). A curve remains the
  fallback for self-loops or when no route exists.
- Diagram pages: containers are movable. Drag a container by its header (or
  focus it and press Shift+arrows) to move it with its nodes; arrows re-route
  from actual positions, so a target moved above its source gets a direct
  upward curve instead of a loop. Positions are remembered per viewer, per
  page and view, and ⟲ or `r` restores the automatic layout. Fit frames
  the moved layout.
- Diagram colour themes. `assets/diagram-themes.json` (shared) holds the four
  Catppuccin flavours — Mocha, Macchiato, Frappé, Latte — and a page can
  offer any of them with a picker remembered per viewer, or lock to one.
  Custom themes (`--theme-file`, optionally `extends` a built-in) are
  validated so kind colours stay at least ΔE 8 apart and text stays
  readable. `flow-diagrams` and `codebase-onboarding` builders take
  `--theme`, `--themes` and `--theme-file`; `semantic-pr-review` stays
  locked to Mocha and its verifier rejects a page offering other themes.
- Diagram pages (`flow-diagrams`, `codebase-onboarding`,
  `semantic-pr-review`): a ▴ button or `h` minimises the header to the tab
  row and its controls, remembered per viewer like the side panels. The live
  feed indicator moves beside the controls so it stays visible.
- `flow-diagrams`: live updates. A drawn page exposes
  `window.diagram.update(patch)` (and `api.update` for extensions), which
  changes data on existing nodes and edges and redraws only those; fields
  that place an element are refused, since the layout is fixed. A model's
  optional `live: {url, every}` makes the page poll a state file;
  `scripts/update_state.py` writes that file atomically for agents and
  scripts, checking ids against the model. `build_diagram.py` gains
  `--css`/`--js` to inject an extension, and `examples/status-tracker/`
  draws pending/running/done/failed/skipped. `references/live-updates.md`
  explains how to turn a diagram into a state tracker.
  `semantic-pr-review`'s verifier now rejects a page with a live feed
  instead of grepping the shared page for `fetch(`.
- **Breaking:** `semantic-pr-review` 2.0.0 renders through the shared
  flow-diagram page. The scaffold now writes one self-contained HTML page
  instead of a host fragment, so `render_standalone.py`,
  `prepare_standalone.py`, `pr-explorer-template.html` and
  `pr-explorer-base.css` are removed, and `verify_pr_explorer.py` takes the
  page (`--standalone` is gone). Systems become containers and colour now
  means node kind (`systems[].color_token` is ignored); nodes and edges take
  an optional `kind`, otherwise derived from the paths; changes are drawn as
  corner marks, and a `PR delta` tab appears when the PR touches only part of
  the path. Everything PR-specific — orientation, notices, handoff cards,
  markdown excerpts — lives in the skill's own `pr-extension.js`/`.css`.
  Models from 1.x build unchanged; pages built by 1.x no longer pass `--strict`.
- Add the `flow-diagrams` skill: interactive Catppuccin Mocha flowcharts and
  block diagrams from a small JSON model, using the visual language extracted
  from `codebase-onboarding` (one hue means one thing, red only for failure,
  container borders for ownership), with labelled groups, header tags, inline
  code snippets, step tours and drill-down views. It is also the library the
  other diagram skills draw with: `diagram_core.build` hooks
  (`check_group`/`check_node`/`check_edge`) and page extension hooks
  (`header`, `nodeCard`, `edgeCard`, `sourceBlock`, `decorateNode`,
  `decorateEdge`, `legend`, `searchText`) let a consumer add domain meaning
  without the library learning it.
- `codebase-onboarding` renders through the shared diagram core. The
  page, kinds table, `diagram_core.py` and visual language are now
  byte-identical copies of the files `flow-diagrams` owns, kept in step by
  `scripts/sync_shared_diagram.py` (`--check` runs in the test suite). Models
  and output are unchanged apart from legend definitions worded for any
  diagram.
- `space-domain-awareness` 1.1.0: add §16 operational recipes in a new
  `references/operations.md` (maneuver detection on sparse optical arcs,
  fit acceptance and publish gates, timing calibration and sensor-bias
  policy, tracking and catalog correlation, detection and image-processing
  methods, tracklet linking and estimation methods, fusion, behaviour,
  characterization and conjunction methods, RF and radar recipes,
  fingerprinting and re-identification, a sensor-tasking objective and
  scheduler, orbit transfers as the watcher sees them, a ranked casebook of
  symptoms, causes and fixes); four operating rules and new
  quick numbers; sensor sensitivity scaling, RF and radar processing,
  thermal-infrared and resolved-imaging modality rows, colour and
  polarization,
  detection and measurement numbers, frame calibration, photometric
  systematics, magnitude corrections, earthshine and scheduled signature
  changes (§3–5); integrators and semi-analytical propagation (§7); orbit
  classes, GEO regime bands and photometric pattern of life (§9); conjunction
  screening validity, context and RPO geometry (§10); format gotchas and a
  receiving-side checklist (§11–12); playbook pointers and a photometric
  confirmation rule (§13).
- `space-domain-awareness` 1.0.1: adopt the updated claude.ai description, which
  widens triggering to any satellite-tracking data work (even when SDA is not
  named) and adds data-lake/ingestion design and threat or intent assessments.
- Add the `space-domain-awareness` skill, imported from the claude.ai-synced
  copy: SDA/SSA observation reduction, orbit determination and propagation,
  track association, maneuver and anomaly triage, conjunctions and pipeline
  design. Sections 3–15 moved into `references/` to fit the entrypoint budget.
- Add a work profile (`--set-profile work`): a marked machine skips or refuses
  personal skills, refuses global instructions and cloud bootstrap, and the
  cloud sync script refuses to run. Cleared only by deleting the marker.
- Add the `codebase-onboarding` skill: an architecture map and/or end-to-end
  flows rendered as a self-contained, interactive Catppuccin Mocha page, with
  one container per source file, a live legend of shape, colour and arrow
  meanings, and real syntax-highlighted excerpts on hover.
- Bundle the pinned ASD-STE100 skill, reference, examples and linter.
- Remove the unreleased Symphony orchestrator: the `skills symphony` command,
  the dashboard's Symphony setup form, its worker templates, monitor, docs and
  the Symphony-worker branches in `code-review`, `diagnosing-bugs`, `research`
  and `tdd`. The last commit containing it is tagged `archive/symphony`.

### Curated skills (pending major release)

- Replace the broad Matt offering with ten repository-owned forks plus the
  existing interactive implement fork, with attribution, source hashes and
  shadow protection. `--matt-skills` is a curated alias; `--matt-ref` is retired.
  Preserve unrelated installed skills and their receipts during migration.
  Curated migration preflights legacy ownership and copy/link mode across all
  roots before writes.
- Require status updates at pickup/checkpoints/completion and verify transitions
  by rereading the issue.
- Remove mandatory global visualization-first guidance.

### Added

- Verify the existing Ponytail import with upstream/license vetting and isolated
  copy/link, package-scope, and vendored-drift regression coverage (DIE-61).

- Shared Linear work tracking and handoff guidance in `global/AGENTS.md`, with
  a per-repository mapping example, offline handoffs, and documented global
  instruction-loading gaps across supported agents. Existing link/copy and
  cloud sync paths carry the guidance; connector authentication stays separate.

- `ponytail` vendors the core simplicity skill from `DietrichGebert/ponytail`
  at commit `356918eba965ee1eac64bd3a7f0dd02108350de5`, with its MIT license,
  agent display metadata, and an upstream SHA256 pin for offline drift checks.
- `cloudflare-artifacts` bundles a portable, dependency-free Node.js uploader
  for the existing public artifact library, with checksum verification,
  immutable links, retry support, and instructions for agent credentials and
  authorized GitHub issue links. Publishing keys remain outside the skill.
- `plugins.json` declares the Claude Code plugins and marketplaces every
  machine should have, and `skills plugins` (or `install.py --plugins`)
  installs the ones a machine is missing, registers any marketplace they need,
  and re-enables any that is installed but switched off. `skills status`
  reports the same reconciliation, so one command now answers "is this machine
  current" for skills *and* plugins — previously it answered for half of them
  and said nothing about the other half. Marketplaces are registered before
  anything installs from them, and an undeclared plugin is reported and never
  removed: the manifest is a floor for what every machine has, not a warrant
  to delete what someone installed on one of them on purpose. Only user scope
  is governed, because a project- or local-scope plugin belongs to the
  repository that asked for it. Nothing pins a version — marketplaces
  auto-update their plugins in the background, so a pin would describe a state
  no machine actually holds. Set `SKILLS_PLUGIN_STATUS=off` to drop the
  section on a machine whose hook should not ask.

- `implement`, forked from `mattpocock/skills` at v1.2.3 (`6acc160`) and
  extended with one section: it asks, before writing any code, whether to build
  the work in one pass or section by section — stopping after each slice to say
  what it does and why — so a user who wants to follow the work can. It keeps
  upstream's name because the name is a dispatch target: `ask-matt` routes to
  `/implement` in six places and `to-tickets` hands it the ticket frontier, so a
  fork under another name is one the pipeline never reaches, and renaming it
  there would mean editing upstream's files in place.

- `SHADOWED_SKILLS`, the mechanism that lets a fork keep upstream's name without
  the two contesting it on every update — a plain install refusing, `--force`
  handing the name over, and the next `--matt-skills` taking it back. Upstream's
  copy is fetched and byte-verified like everything else and then not installed,
  so a shadowed name is an ordinary bundled skill: versioned, diffable, and
  reconciled by `--status` like the rest.

  It is not `MATT_SKILLS_SKIP`, and the difference is the point. Skip matches the
  first path component under `skills/`, which upstream uses for categories;
  `implement` lives at `skills/engineering/implement/`, so a skip entry naming
  the skill matches nothing while looking exactly like it works — the install
  reports success and upstream's copy lands anyway. Shadowing matches the skill
  name, after discovery has flattened the category away, and a test pins the
  difference so the plausible-looking version cannot come back.

  Because a shadowed skill is never installed, nothing else can see it change:
  the byte verification covers what gets installed. So each entry records the
  SHA256 of upstream's entrypoint at the revision the fork was taken from, line
  endings normalised, and every install compares it against what it just
  fetched. A default install stops, which at the pinned revision means it fires
  in exactly one situation — somebody moved `MATT_SKILLS_REF` without
  reconciling the fork. A caller who named a revision with `--matt-ref` gets a
  warning instead, the same rule the version pin already follows and for the
  same reason. Upstream dropping the skill stops a default install too: a
  rename or a retirement leaves the fork as the only copy under that name, which
  is a decision rather than a state to inherit silently. The recorded ref is a
  literal on purpose — pointing it at the pin would make the two equal by
  construction and degrade the diff the error prints to `X..X`. See
  [`docs/matt-pocock-skills.md`](docs/matt-pocock-skills.md#forking-implement).

- Skills carry a `version:` in their frontmatter, and the dashboard shows it.
  A row states the checkout's version, or `installed → checkout` when the two
  differ, and marks the case the field exists to expose: contents that changed
  while the version did not. The validator requires the key and, when git can
  resolve the last release tag, fails a skill whose files moved without its
  version moving — a version nobody bumps lies confidently, so it is enforced
  rather than remembered. Vendored skills carry none by design: the recorded
  SHA256 covers their frontmatter, so a key added here would read as upstream
  drift, and they display as `vendored`.
- `skills uninstall NAME` (and `install.py --uninstall`) removes an installed
  skill, backing it up to `.skills-backups/` first and clearing every record of
  it — the receipt, the external-ownership manifest, and any visibility choice
  made about it. `--all` clears everything this collection installed in a root
  and `--orphans` clears only the entries whose skills have left the
  collection, which is the state that previously sat in a receipt with no
  command able to remove it. It refuses a directory no record claims and that
  differs from this checkout, so it is safe to point at a shared root, and it
  never removes the root itself.
- Every install records the root it touched in `~/.dm1681-skills-roots.json`,
  and `skills status --all` reconciles every root on the machine — project and
  user scope together — instead of only the one you are standing in. A name
  present in more than one root is reported as `shadowed` when the copies are
  identical and `divergent` when they are not; only the latter is actionable,
  because a machine-wide install produces identical copies on purpose. Which
  copy an agent actually reads is the harness's rule, so the report names every
  root involved and never claims a winner. The index is a cache: it holds no
  skill names, deleting it costs nothing, and a failure to write it can never
  fail an install.
- `u` in the dashboard checks whether this checkout trails origin, per skill.
  It costs a fetch, so it is opt-in and threaded rather than run at startup,
  and a check that could not reach an answer is shown as unknown rather than
  as up to date.

### Changed

- Document Claude Code's conditional native `AGENTS.md` support while keeping
  the `CLAUDE.md` import as the compatibility default. Clarify nested guidance,
  global instruction imports, and the unchanged skill-directory mappings;
  update scaffold comments and retain the two-file scaffold.

- The dashboard's colour contract is now one valence ramp: grey means nothing
  happens, green an install, peach a replacement or a removal, red a failure.
  Green previously meant "already up to date" and blue meant "install", so the
  hue that reads as success was attached to the row where nothing happens;
  blue now carries a skill's version instead. An aggregate — the review's write
  total, the key that commits the plan — is green only when every write in the
  plan is additive.

- `--pstack` installs the [pstack](https://github.com/cursor/plugins/tree/main/pstack)
  plugin's 44 skills — `poteto-mode`, `architect`, `interrogate`, `why`, and 21
  `principle-*` skills — as a second optional external collection beside
  `mattpocock/skills`, with `--pstack-ref` to name a revision and a `pstack`
  row in the dashboard. It ships inside a monorepo and publishes no tags, which
  is the whole difference: the pin is a bare commit with nothing readable in
  it, so `PSTACK_VERSION` records the release that commit's plugin manifest
  declares and a default install stops if the two have come apart. The byte
  verification is scoped to `pstack/` so an unrelated plugin's `.gitattributes`
  cannot fail the install, and discovery is rooted at `pstack/skills/` so a
  sibling plugin's skills can never be picked up. `automations/benny/` and the
  top-level `agents/` are left out on purpose — the first sits outside the
  manifest's own `./skills/` pointer, and the second is a Cursor subagent
  directory this installer has no root for. See
  [`docs/pstack.md`](docs/pstack.md).
- A root now records which external collection placed which skills, in
  `.skills-external.json` beside its receipt. Nothing in a skill directory says
  where it came from, and two collections that both hide most of what they ship
  need that answer: `mattpocock/skills` hides 20 of its 35 and pstack 39 of its
  44, so without it each dashboard row would list the union and unhiding under
  one would silently unhide the other's skills.
- Installing a collection over a name another one already owns stops and names
  it, rather than replacing it silently. pstack and `mattpocock/skills` both
  ship `tdd` and `teach` and disagree about what they mean, and the failure is
  semantic rather than mechanical: nothing errors, and an agent asked for `tdd`
  just runs the other workflow. Every root is checked before any root is
  written, so a conflict in the second leaves the first untouched. Attribution
  falls back to the collection's marker directory where no record exists — the
  commonest starting state is a root installed by a release that never wrote
  one, and trusting the record alone would fail open on exactly that upgrade
  path, copying most of a collection before `install_one` refused on a name it
  could not explain.

  `--force` accepts the replacement and backs the old copy up, and `--uninstall`
  is the other way out: a skill an external collection placed through this
  installer now counts as this installer's to remove, and removing it clears
  the ownership with it, so the advice the error prints actually works.
  Ownership otherwise moves with the files, so the winner's own next update is
  an update rather than a conflict with itself, and a visibility choice
  recorded against the losing collection is dropped rather than re-applied —
  the name now means a different skill.

  Refusing a conflict is separate from `--force`, because the dashboard passes
  `force=True` so an external row can offer "update". That offer is to refresh
  one collection, not to take a name from another, so the dashboard now refuses
  cross-collection replacement and surfaces it as a failure while still
  updating its own files.

- `code_preview` nodes take an optional `change_note`, a sentence saying what
  this pull request did to the node. It replaces the derived one, so "added"
  can read "Split the old inline branch into a registry lookup" instead —
  the status word says a thing changed, not what the change was, and this is
  the line a reader uses to decide whether the node is worth opening. It must
  be a non-empty string when present: an empty one would render as a blank
  line and a non-string as `[object Object]`, so the scaffold rejects both
  rather than letting either reach the page.

### Changed

- The mattpocock/skills fetch is now one parameterized pipeline shared with
  pstack rather than a single-collection path: `install_upstream` takes an
  `UpstreamCollection`, and the three verification helpers lost their
  `matt_skills_` prefix (`checkout_head`, `checkout_worktree_changes`,
  `checkout_content_mismatches`, the last of which takes the path prefix to
  compare). `install_matt_skills` keeps its signature. The verification is
  subtle enough — a rewriting `.gitattributes` that one copy catches and the
  other does not — that a second hand-written copy of it would have drifted.

- A node's hover card reads as four things in order — what the node does, what
  the PR did to it, the detail behind that, then what crosses the boundary.
  The change used to be a bare status word prefixed onto the summary with a
  middot (`added · Normalizes every…`), which read as a label rather than a
  sentence and left the summary sharing a line with the first bullet. The
  summary is still the first line of `purpose` and the bullets are still the
  rest of it, so no existing model needs editing; a node with no `change_note`
  falls back to a sentence per status (`Added in this pull request.`,
  `Unchanged context.`, and so on) rather than the bare word.

  One authoring consequence: end the summary as a sentence rather than with a
  colon. The change line now sits between it and the bullets, so a trailing
  `:` points at the wrong line.

## [10.0.1] - 2026-08-19

### Fixed

- `--status --check-origin` no longer reports an unpacked release archive as
  work to do. An archive has no `.git`, which the check read as "not on a
  branch" and counted as `behind`, so every archive install failed the check
  forever while being perfectly current — in the one place the exit code
  matters, since a `SessionStart` hook or CI job is what gates on it. Not being
  able to tell is not a finding: the check now separates `unknown` from
  `behind`, names why it cannot tell (no `.git`, a detached HEAD, an
  unreachable remote, no matching remote branch), and only a real `behind`
  counts. `10.0.0` shipped the defect, and it is reachable only through the
  opt-in flag; plain `--status` was always correct.

## [10.0.0] - 2026-08-19

### Added

- `skills status`, and `install.py --status` behind it, answering which
  installed skills need updating. It reconciles three things that can
  disagree — the receipt a root was installed with, the directory as it stands
  now, and what this checkout ships — and reports `current`, `drifted`,
  `missing`, `orphan`, `untracked`, or `mode` per skill per root. Comparing
  only two of them is what let `orchestrate-olympus` sit in a receipt for two
  releases after the collection stopped shipping it, and let a root claim an
  install that was not on disk. A skill that is both untracked and different
  reports `drifted`: the receipt gap is bookkeeping, and the difference is what
  a reinstall fixes.

  The receipt was write-only before this. `write_receipt` had recorded one on
  every install since the first release and nothing ever read it back, so a
  receipt could contradict the directory beside it indefinitely; `read_receipt`
  and `root_status` are what turn "what is on disk" into "what was installed,
  and is it still that". The command needs no `textual` and no terminal, so a
  `SessionStart` hook or a CI job can gate on it, and it exits `3` when there
  is work — deliberately not `1` or `2`, which already mean the run itself
  failed, so a caller can tell drift from a broken check.

- Two checks that look past this checkout. A vendored skill now records the
  SHA256 of its upstream bytes, so editing the copy here instead of upstream is
  caught with no network and no second checkout — the failure the provenance
  note warns against but nothing could detect, since the existing test only
  asserted the note exists. The hash is taken over content with line endings
  normalised: the same file measures 45,958 bytes on Windows and fewer on
  Linux, so hashing raw bytes would have reported drift on one platform and
  nothing on the other. `--check-origin` fetches and reports whether the
  checkout trails its remote, which every other answer depends on — a skill
  that matches a three-commit-stale source is not up to date in any useful
  sense. It is opt-in because it costs a fetch, and it fails soft with a stated
  reason on a detached HEAD or an unreachable remote rather than hanging on a
  credential prompt.

- `olympus-report-progress`, vendored from the Olympus repository
  (`.claude/skills/olympus-report-progress/SKILL.md` at commit `252f467`) and
  otherwise byte-for-byte identical to it. Olympus skills are normally thin
  wrappers over versioned repo docs; this one is the documented exception,
  because the sessions that most need it run in unrelated repositories where
  those docs do not exist, so it carries its whole spec inline. That makes it
  869 lines against a 150-line entrypoint budget, and `validate_repo.py` warns
  about it — the warning is correct and the length is deliberate. A note at the
  top of the file names its upstream and the re-sync rule, because a second copy
  drifts and nothing else would say so. It declares `global_default: false`: it
  is designed to run in arbitrary repositories, but does nothing without a
  reachable Olympus server, so it stays selectable rather than pre-selected. It
  prefers an MCP adapter and falls back to plain HTTP, so the installer
  registers no MCP server and gains no MCP awareness.
  `tests/test_validate_repo.py` previously asserted that no shipped skill
  warns at all; it now names this one exception and still fails on a warning
  from anything else, including a description warning from this skill.

- The dashboard lists `matt-skills` as an external tool row. Selecting it
  unfolds the installed skills that ship `disable-model-invocation`, each
  toggleable between hidden and model-visible; choices are recorded in
  `.skills-model-invocation.json` and re-applied after an update, so a
  refresh cannot silently re-hide a skill the user enabled. External-tool
  presence is probed by a per-tool marker directory, because one install can
  drop a dozen directories under names that differ from the row's.
- A `GLOBAL INSTRUCTIONS` row in the dashboard, so the user-level
  `~/.agents/AGENTS.md` + `~/.claude/CLAUDE.md` files are installable from
  the TUI and not only via `--global-instructions`. The row is diffed and
  backed up like a skill: its pill compares both managed files against what
  the currently chosen copy/link mode would write — flipping the mode can
  honestly flip the pill, because installing in the other mode really would
  replace the files — replacement goes through the same confirm-and-backup
  flow, and the review step lists each target file with its
  `.skills-backups` destination. The write itself still runs through
  `install.install_global_instructions`.

- A cloud default that installs nothing. `install.sh --cloud-bootstrap`
  registers a user-scope `SessionStart` hook
  (`scripts/cloud-session-start.sh`) and stops, so a cloud environment's setup
  script is three lines that never need editing again. On a session where none
  of these skills are installed, the hook puts the catalog and the exact
  install commands into the agent's context and tells it to ask before
  installing anything. A setup script runs before anyone is present to consult,
  so every skill set it hard-codes is one chosen on the user's behalf and
  re-chosen by hand in a web UI field whenever it should change; moving the
  decision into the session puts it where somebody can actually answer.
  The offer stays silent once any bundled skill is installed, silent when
  `~/.claude/.skills-cloud-declined` exists — declining has to outlive the
  session that declined — and silent for a whole environment on
  `AGENT_SKILLS_CLOUD_OFFER=off`. It lists graphify and mattpocock/skills with
  their prerequisites, and names the `code-review` collision with Claude's
  built-in. Registering the hook merges into existing settings and never
  rewrites a `settings.json` it cannot parse.
- The offer's "everything suggested" command is generated from
  `global_default`, naming each skill explicitly rather than pointing at
  `--non-interactive`. That flag means *every* bundled skill, so suggesting it
  would machine-wide install exactly the narrow skills the flag marks as not
  wanting that — which is how the previous cloud setup script had come to
  install `wow-addon-dev` into every session. Generating the command from the
  flag keeps the two from drifting.

- `viz-driven-dev`, a skill carrying the hypothesis-first visualization
  workflow that previously lived inline in `global/AGENTS.md`. The global
  instructions keep a short pointer, so every session stops paying for
  guidance that only feature work needs.
- `validate_repo.py` warns when a `SKILL.md` passes 150 lines or its
  description lacks "Use when" trigger phrasing. Warnings do not fail the
  run; they encode the skill conventions instead of documenting them in
  prose.

- `global/AGENTS.md` holds user-level instructions that apply to every project,
  installable with `install.sh --global-instructions` or by setting
  `AGENT_GLOBAL_INSTRUCTIONS` for the sync script. Both are opt-in. The default
  `link` mode writes pointer files chaining `~/.claude/CLAUDE.md` ->
  `~/.agents/AGENTS.md` -> this checkout, so the repository stays the single
  source of truth; `copy` writes the text into `~/.agents/AGENTS.md` for agents
  that do not resolve `@path` imports. Existing files are backed up first.

- The dashboard groups its rows under `YOUR SKILLS` and `EXTERNAL TOOLS`, and
  graphify is now selectable and installable from that second group instead of
  only through the `--graphify` flag. The split is behavioural, not cosmetic:
  an external tool follows `--scope` but ignores copy/link because its own
  installer decides the shape, reports `PRESENT` rather than `UP TO DATE`
  because there is no source here to diff it against, and offers `update`
  rather than `skip` when present, since re-running an external installer
  upgrades. The review screen names what it cannot account for — an external
  tool's writes are neither counted nor backed up by this collection. Register
  a tool in `install.EXTERNAL_TOOLS` and wire it in
  `SkillsApp.external_installers`; a test pins the two together so a registry
  entry with nothing behind it fails in CI rather than at install time.

### Changed

- A bare `skills` opens the dashboard instead of the guided flow. The step-by
  -step install used to open whenever the destination had no receipt, so the
  case where a walkthrough was least wanted — a directory nothing had been
  installed into, where someone typing `skills` is asking what exists — is
  exactly the case that got one. `skills` is a question now, and answering it
  never starts an install. `skills install` into a fresh destination is
  unchanged, and `--guided` and `G` still ask for the flow deliberately.

- `--matt-skills` fetches `mattpocock/skills` with git instead of shelling out
  to `npx skills@latest`. The upstream CLI only copied files — a checkout and
  its staged output are byte-identical — so the transport swap changes nothing
  about what lands on disk, while `git` replaces Node.js 18+ as the one
  requirement for that path. The revision is pinned by `MATT_SKILLS_REF` rather
  than always taking `main`, so two installs a week apart match, an update is a
  reviewed commit, and `git diff` between two refs shows what an update would
  change. `MATT_SKILLS_COMMIT` records the commit behind that tag, so a
  force-moved tag upstream stops the install instead of silently changing what
  lands. The new `--matt-ref` takes a tag, a branch, or a commit SHA
  (`--matt-ref main` restores the old track-upstream behavior) and refuses an
  empty value rather than falling back to the pin; every install prints the ref
  and the commit it resolved to. The disposable checkout takes no line-ending
  conversion and none of the user's git hooks — `core.autocrlf` would install
  different bytes on Windows than everywhere else, and a `post-checkout` hook
  inherited through `init.templateDir` or `core.hooksPath` runs before the copy
  and can edit files the commit check would still call correct — and the
  install confirms the checkout still matches the commit before copying
  anything. That confirmation is asked twice: `git status`, and a raw-byte
  comparison against the blobs the commit records, because a `.gitattributes`
  in the fetched revision can set `eol`, outrank the config the checkout
  passes, and leave a rewritten tree that git still reports as clean. The
  fetch also runs with `GIT_TERMINAL_PROMPT=0` and `GIT_ASKPASS=echo`, so a
  `401` fails immediately instead of waiting on a password nobody is there to
  type. Discovery walks the checkout for `SKILL.md`
  instead of assuming upstream's directory depth, skips the top-level
  `skills/deprecated/` category, and stops on a name claimed by two categories.
  The per-agent staging mapping is gone: the skills carry no agent-specific
  content, so every selected root gets the same files.
- `semantic-pr-review`'s entrypoint dropped from 212 to about 120 lines. Build
  commands and the browser verification procedure moved to a new
  `references/build-and-verify.md`, and prose that duplicated the other
  references now points at them instead, so the entrypoint is a router rather
  than a second copy.
- The repo `AGENTS.md` and `global/AGENTS.md` are trimmed to purpose, gotchas,
  and pointers; structure an agent can discover by listing files is no longer
  restated.
- `semantic-pr-review` explorers are dark-only, using Catppuccin Mocha for
  every excerpt so a preview reads identically for every viewer instead of
  shifting with the reader's system theme.
- `scaffold_pr_explorer.py` gained `--check`, which reports every model
  violation at once and writes no artifact, and now rejects previews over 12
  lines or 110 characters wide rather than treating those limits as advice.
  `--source-ref` defaults to `pr.evidence_sha` when present, falling back to
  `pr.head_sha`, so a model analyzed against a snapshot other than the PR head
  still validates.

### Fixed

- The published `.tar.gz` and `.zip` contain the files their own installer
  imports. The release workflow copies an explicit allow-list, and it was never
  updated when `9.0.0` added the `skills` command, so three documented paths
  crashed for anyone who downloaded an archive instead of cloning:
  `install.py --setup-path` imports `skills_cli`, which was not there and
  raised `ModuleNotFoundError` — the very command that exists so `skills` can
  be bootstrapped on a machine without it; `--global-instructions` reads
  `global/AGENTS.md`, which was not there; and `--cloud-bootstrap` registered a
  SessionStart hook pointing at `scripts/cloud-session-start.sh`, which was not
  there, so the hook failed every session. `skills_cli.py`, `skills_tui.py`,
  `global/`, `scripts/`, and the two agent guides are now packaged, and the
  list carries a comment saying what the rule is, since an allow-list silently
  goes stale exactly this way.

- `semantic-pr-review` draws a markdown code excerpt as the document it is,
  rather than as its own markup. A `code_preview` with `"language":
  "markdown"` now renders headings, bold and italic, inline code, bullet and
  numbered lists, blockquotes, rules, and fenced code blocks — the fenced
  blocks highlighted in the fence's own language — so a tooltip pointed at a
  `.md` file reads as prose instead of as a wall of `#` and `**`. Every other
  language is untouched and stays raw, highlighted source.

  The excerpt itself does not change: `code_preview.code` still holds the
  file's bytes and `verify_pr_explorer.py` still compares them to the blob at
  the pinned commit, so a markdown preview is exactly as source-backed as any
  other — only the drawing differs. Rendering builds every node through the
  DOM and never `innerHTML`, so raw HTML inside an excerpt is shown as the
  literal text it is; a link becomes a link only under `http`, `https`, or
  `mailto`, and anything else renders as its label. An excerpt is a slice of a
  file, so a fence it opens but never closes keeps its lines instead of
  dropping them. Three more verifier guards, checked to fail on a template
  without the feature, cover the renderer, its stylesheet surface, and the
  link scheme restriction.

- `semantic-pr-review` renders line breaks and bullets in the rich tooltip's
  context copy and in the detail panel, instead of collapsing them onto one
  line. `renderCodeAware` split the value only on backtick runs and appended
  the rest as a text node, where HTML whitespace rules turn an authored
  `- one\n- two` into a run-on sentence. Nothing rejected the newline on the
  way in — the scaffold passes these fields through untouched and validation
  is silent about them — so the break only ever showed up in a browser.
  Multi-line values now render one block per line, with `-`, `*`, and a
  literal bullet promoted to a real bullet whose wrapped text stays aligned.
  Values with no newline take an early return through the original code path
  and render byte-identically, so only the broken case changes.

  The blocks are `<span>`s promoted by CSS rather than a `<ul>`: these values
  land in a `<p>` and in several `<span>`s, where a list or `<div>` is invalid
  and the HTML parser hoists it out of its container. In a node tooltip a
  multi-line `purpose` also moves the trailing `Receives: … Sends: …` sentence
  onto its own line, which otherwise rode on the last bullet.
  `verify_pr_explorer.py` gains two quality guards, checked to fail on a
  fragment built before this fix, so a template that loses either the renderer
  or the stylesheet rule is caught rather than silently regressing.

- A skill with no `agents/openai.yaml` describes itself in the dashboard and the
  cloud offer instead of reading "Bundled in this collection." `skill_summary`
  falls back to the SKILL.md frontmatter `description`, cut at its first clause:
  a description is written for matching, so it states the gist, then a dash, then
  everything the gist glossed over, and its first *sentence* runs to 250
  characters for one bundled skill. `viz-driven-dev` ships no interface file and
  was the skill with nothing to show.
- `./install.sh --setup-path` writes the `skills` launcher, so the command can
  be bootstrapped on a machine that does not have it. The documented route was
  `skills setup-path`, which is circular — `setup-path` is what creates
  `skills` — and nothing else wrote the shim, so on a fresh clone the command
  was unreachable and every attempt ended in `command not found`. The installer
  is always present in a checkout, so it is the one thing that can break the
  loop; it delegates to the same code, and `skills setup-path` remains correct
  once the command exists. A successful install now also names the command when
  the shim is missing, rather than leaving the gap to be discovered later.
- `--setup-path` honours `--home`, deriving the shim directory the same way
  `DEFAULT_BIN` does instead of reading the real home at import time. Every
  other path already isolated on that flag, so a test of this one could only
  describe the machine it ran on: it passed on a fresh checkout and failed on
  any machine that had actually run `--setup-path`, which is the inverse of a
  useful signal.
- The Windows leg of CI is green again. Two test harnesses, not the installer,
  were platform-bound: a `#!/bin/sh` stand-in for `uv` cannot be executed by
  `CreateProcess`, which has no shebang support, so it is written as a `.cmd`
  there; and a hand-written launcher shim omitted `skills.cmd`, the only name a
  `shutil.which` matching on `PATHEXT` can find, so it now calls `write_shims`
  rather than keeping a copy that has to remember.
- The `sync-agent-skills.sh` tests are skipped on Windows, with the reason
  stated. `AGENT_SKILLS_DEST` is colon-separated, so an absolute Windows path
  cannot survive it — `C:\Users\x` splits into a root of `C` plus a remainder,
  and the run deposits a stray `./C` tree in the working directory, which is the
  repository when the suite runs from a checkout. That is a real limit of the
  POSIX script rather than something a test can pass its way around; the script
  is the POSIX and cloud entry point, and Windows installs through `install.ps1`,
  which CI covers in its own job.

- Installing or updating graphify no longer leaves its instruction block
  appended to pointer files this repository manages. `install_graphify` strips
  a trailing `# graphify` section from `~/.claude/CLAUDE.md` and
  `~/.agents/AGENTS.md` when the managed chain to `global/AGENTS.md` already
  carries the registration, so the same instructions stop loading twice into
  every session. Only a trailing block is touched, and only while the
  instructions stay reachable; the section `copy` mode inlines mid-file is
  left alone.

## [9.0.0] - 2026-08-05

### Added

- A `skills` command that works from any directory. `skills setup-path` writes
  launcher shims into a directory on `PATH` — a POSIX shim for Git Bash, WSL,
  and Unix shells, plus a `.cmd` shim for PowerShell and cmd.exe — each
  remembering where this checkout lives. `skills install NAME` then installs
  into the current project's `./.agents/skills` and `./.claude/skills` without
  naming a path. `--add-path` adds the directory to `PATH` for you: on Windows
  by editing the current user's registry environment, never `setx`, which
  silently truncates a `PATH` longer than 1024 characters.
- A Textual interface replaces the prompt-driven wizard, in one shell with two
  modes. The dashboard lists every skill with its live state — not installed,
  up to date, or differing from this checkout — beside a sidebar carrying the
  view filter, destination, and copy/link mode. A first install into a
  destination with no receipt instead opens a four-step guided flow (where,
  which, how, review) that explains what a repo-level install means and spells
  out every write and backup before touching disk. `G` switches modes;
  `skills install --guided` / `--no-guided` forces either.
- Colour now carries meaning rather than decoration, and the contract holds
  across both modes: mauve is your selection, blue an additive install, peach a
  replacement whose old copy is backed up, green means already identical, teal
  is a location, yellow an advisory, and red is reserved for failure — so a
  healthy run is provably red-free. A skill's state is painted in the colour of
  the consequence of selecting it, so the hue carries from the state pill to
  the action verb to the review screen.

### Changed

- **Breaking.** `textual` is now a dependency. `uv` provisions it from the
  lockfile automatically; a bare-Python run without it can still install
  anything by naming it (`--skill NAME`), and says so rather than failing with
  a traceback.
- **Breaking.** `--no-color` is gone. It configured the hand-rolled terminal UI,
  which no longer exists; the dashboard follows Textual's own theming.
- The two-phase global/project selection is gone with the wizard. The dashboard
  installs one scope at a time and switches between them with a keypress, which
  is the same reach in fewer concepts.
- `--interactive` and `--non-interactive` now open and suppress the dashboard.
  `--graphify`, `--matt-skills`, and `--target` stay scripted-only and say so
  instead of being silently ignored.

### Removed

- The numbered-prompt and arrow-key interface, its Windows virtual-terminal and
  raw-key plumbing, and the two-phase wizard: 666 lines out of `install.py`.

## [8.1.0] - 2026-08-05

### Added

- The guided installer now runs two skill-selection phases instead of asking
  for one scope. Phase one picks machine-wide skills; phase two is an opt-in
  project install that marks anything already chosen globally as `already
  global` and leaves it unchecked, since a project copy of an already-global
  skill is redundant. Either phase accepts `none`, so global-only and
  project-only installs are both normal, and one run can populate both scopes.
- Skills can declare `global_default: false` in `agents/openai.yaml` to be
  listed without being pre-selected for a machine-wide install. `wow-addon-dev`
  uses it: a narrow, domain-specific skill should not reach every unrelated
  session just because the wizard's defaults were accepted.
- `wow-addon-dev` ships `agents/openai.yaml`, so the wizard shows a real
  one-line summary instead of the generic `Bundled in this collection.`

### Changed

- `--scope` is now a scripted-install control only. The wizard no longer asks
  it, because a single run can install into both scopes.

### Fixed

- A bare `./install.sh` with no usable terminal no longer installs everything
  silently. It skipped the wizard and fell through to "every skill into every
  root", which made exactly the choices the wizard exists to collect --
  including a machine-wide install of a skill marked `global_default: false`.
  It now exits with an actionable error. This is reachable in practice: a pty
  shell such as Git Bash on Windows hides the terminal from Python, so the
  wizard cannot start there. Explicit runs are unchanged, and
  `--non-interactive` still accepts every default.
- The wizard says when a terminal cannot provide arrow-key selection instead of
  silently serving numbered prompts. Selection is checkbox-based -- Space
  toggles, Enter confirms -- but a pty shell falls back to numbers, and nothing
  distinguished "your terminal is limited" from "this is the interface".
- Continuation rows in the review summary keep their alignment. A row with an
  empty label padded the value with leading spaces, which `textwrap` strips, so
  extra destination paths rendered flush against the left margin instead of
  under the value column.

## [8.0.0] - 2026-08-05

### Added

- New `wow-addon-dev` skill covering retail World of Warcraft addon
  development: TOC manifests and load order, the event and widget model,
  SavedVariables, taint and secure templates, the Midnight-era secret-value
  restrictions on combat data, the library ecosystem, performance discipline,
  and BigWigs-packager publishing. Ships a copyable addon skeleton under
  `assets/skeleton/` and a `scripts/check_toc.py` manifest validator.
- `semantic-pr-review` marks every node the PR changed with a corner delta,
  so the change footprint reads at a glance in the full request path and not
  only in the PR delta view. The mark is a shape in the existing muted text
  color rather than a second color channel, and context nodes stay unmarked.

### Changed

- `semantic-pr-review` no longer fails a whole explorer over unusable editor
  links. A `--cursor-root` that is a remote path, sits at a different `HEAD`,
  or holds drifted bytes now omits the affected links with a warning naming
  the reason, and the explorer still builds against its immutable GitHub
  links. A link is still never emitted for a file the scaffold cannot match
  byte for byte, so the guarantee is unchanged — only the failure mode is.
  Each notice travels in the model and renders on the page itself, because
  the person reading the explorer is rarely the operator who ran the
  scaffold and would otherwise never learn that links were dropped.
- `--agent` now defaults to `all`, so a plain `./install.sh` or a bare
  `--skill NAME` installs into every skill root instead of the shared
  `.agents/skills` directory alone. The previous default silently produced an
  install that Claude Code could not see, because Claude reads `.claude/skills`
  and never `.agents/skills`. Narrowing with an explicit `--agent` is unchanged,
  and the guided installer now pre-selects every root. Because the optional
  third-party steps follow the same selection, a bare `--matt-skills` now
  installs for both `codex` and `claude-code`, and a bare `--graphify`
  registers both the `agents` and `claude` platforms.
- `install.py` refuses a `--mode` change instead of reporting it current. An
  existing destination now has to match the requested mode, not merely hold
  equal contents, so converting a copy to a link no longer requires deleting
  the destination by hand. Refusals name the shape found.
- The guided installer no longer offers to download third-party skills. The
  `mattpocock/skills` prompt existed because Olympus orchestration required
  those workflows; with that skill removed, nothing bundled here depends on
  them, so they are installed only via an explicit `--matt-skills`.

### Fixed

- The `semantic-pr-review` explorer now shows which node is selected.
  Selecting a node, or stepping with Previous and Next, set `aria-pressed`
  but matched no style rule, so the flowchart never moved: only the detail
  card and the step counter changed, and a viewer stepping through the path
  saw nothing happen. The selected node now takes the lane's color as an
  outline and a lifted background. The outline avoids widening the border,
  so selection cannot reflow the lane.
- `semantic-pr-review` editor deep links now form parseable URLs on Windows.
  `scaffold_pr_explorer.py` concatenated `cursor://file` with a native
  absolute path. A POSIX path opens with the separator the URL needs, but a
  Windows path opens at its drive letter, so the result was
  `cursor://fileC:\...`: Chromium parsed its protocol as `:` rather than
  `cursor:`, `new URL()` rejected it, clicking the link opened
  `about:blank#blocked`, and `verify_pr_explorer.py` failed every node with
  `invalid Cursor URL`. Links are now built from `Path.as_posix()` with an
  explicit leading separator (`cursor://file/C:/...`), and the verifier maps
  that form back to the on-disk drive path when it checks worktree bytes.
  Because the defect could not reproduce on a POSIX host, the regression
  coverage includes a host-independent unit test that drives the URL builder
  with a `PureWindowsPath`.
- Guided-installer tests no longer read the developer's real home directory.
  Three wizard tests parsed an empty argument list, so `--home` fell back to
  `Path.home()` and the wizard inspected whatever was already installed there.
  A pre-existing install that differed from the checkout added a backup
  confirmation the scripted input never answered, so those tests failed on some
  machines and passed on others. Each test now supplies a temporary home.
- The backup confirmation is now covered deliberately, for both the accept and
  decline paths and for one and several differing paths, instead of being
  reached by accident through ambient state.
- The backup warning agrees in number: one differing path reads `1 installed
  skill path differs`, not `1 installed skill path differ`.

### Removed

- Removed the `orchestrate-olympus` skill and everything that existed to serve
  it: the skill directory (`SKILL.md`, 16 references, `agents/openai.yaml`, and
  `scripts/checkpoint.py`), its nine dedicated test modules, the installer's
  Olympus prerequisite step, and the Olympus framing in the README and
  `docs/matt-pocock-skills.md`. The full contract and its history remain
  recoverable from Git. This supersedes the earlier removal of the Graphify
  lifecycle from that skill; the repository's separate opt-in Graphify
  installer is unaffected.

## [7.1.0] - 2026-07-26

### Added

- Added the `semantic-pr-review` skill. It pins a pull request's immutable head
  SHA, derives semantic layers from responsibilities rather than directories,
  records DTO-labeled runtime handoffs, and builds a self-contained interactive
  explorer through bundled scaffold, render, and strict verification scripts.
- Added packaging and pipeline tests for the new skill covering entrypoint
  routing, install-location portability, standard-library-only scripts, a full
  scaffold/render/verify pass against a Git snapshot, and the fail-closed paths
  for hand-edited previews, mismatched models, and drifting editor worktrees.
- Added installer coverage for multi-skill collections: every bundled skill is
  installed by default, `--skill` still installs exactly one, and `--list`
  reports the full bundled set.

### Changed

- The guided installer now shows the skill selection screen whenever more than
  one skill is bundled and labels each option with that skill's own
  `agents/openai.yaml` short description instead of a generic line.
- The Olympus prerequisite screen is offered only when `orchestrate-olympus` is
  part of the selection, so installing `semantic-pr-review` alone no longer
  proposes an unrelated third-party download.
- `README.md` documents both skills, the new per-skill install example, and the
  snapshot-verification boundary for PR explorers.

## [7.0.0] - 2026-07-16

### Added

- Added source, evidence, artifact, and final Reviewer phases so independent
  Standards and Spec review completes before screenshots and Graphify work.
- Added source-tree and runtime fingerprints, separate Standards and Spec
  certificates, required aggregate-test evidence, exact-head artifact review,
  Graphify refresh markers and dispositions, and exact-head Actions evidence.
- Added one-shot read-only source-review agents, per-worktree runtime bootstrap,
  repository-supported test-output isolation, and mandatory-agent slot priority
  over optional CI Watchers.
- Added a bounded GitHub Actions `5xx` degradation path for one initial WIP
  push and PR publication. Successful exact-head Actions evidence remains
  mandatory before Reviewer CLEAN, readiness, or merge.

### Changed

- Deterministic artifact-only commits may reuse product tests and source-review
  certificates only when source-tree hash, runtime fingerprint, scope, and
  required aggregate evidence still match. Every commit still invalidates the
  final exact-head Reviewer CLEAN.
- Graphify now refreshes once per reviewed source-tree hash and records a
  version, command, and output marker. Generated-output commits do not trigger
  a duplicate refresh when the marker still matches.
- Mechanical evidence metadata receives a narrow provenance-only classification
  only when it cannot alter acceptance meaning and is outside Graphify's
  semantic corpus. Section-level Markdown preservation is explicitly left to
  upstream Graphify public tooling.
- Checkpoint schema v5 replaces the combined source-review state with separate
  Standards and Spec evidence. Migrating a legacy CLEAN/ready checkpoint
  conservatively returns it to `REVIEWING` until the new gates are rebuilt.

## [6.5.0] - 2026-07-16

### Added

- Added separate Graphify structural and presentation freshness dispositions.
  Eligible code-only PRs use `graphify update . --no-cluster`; semantic and
  material architecture changes continue to require the full public refresh.
- Added safe worktree cache seeding rules keyed to the same repository, exact
  starting SHA, and Graphify version. Mutable graph and presentation outputs
  are never shared across branches.

### Changed

- The Worker suppresses Graphify's post-commit hook for intermediate and
  generated-artifact commits, then runs exactly one synchronous final refresh
  per proposed head instead of duplicating background and explicit rebuilds.
- Deferred report, label, and HTML regeneration is truthful and non-blocking
  only when no acceptance or PR evidence depends on it. Autonomous queues
  close accumulated presentation work in one reviewed maintenance PR.
- `GRAPHIFY_MAX_WORKERS` remains an optional per-command optimization that
  requires repository-local timing and stability evidence; no global override
  is forced, including on Windows.

## [6.4.0] - 2026-07-16

### Added

- Added durable follow-up issue capture for external PR feedback that the
  Reviewer assesses `AGREE` but keeps out of the current Worker lane as
  non-blocking or out of scope.
- Qualified candidates include source provenance, verified evidence, deferral
  reason, desired outcome, likely surfaces, acceptance notes, deduplication
  markers, and enough context for a later triage pass.

### Changed

- The Reviewer decides whether follow-up is warranted but preserves review-only
  role boundaries. The parent Orchestrator deduplicates and creates the mapped
  `needs-triage` issue, then returns the link for the Reviewer assessment.
- Follow-up issues are never assigned or marked `ready-for-agent`, do not widen
  current scope, and do not invalidate CLEAN or block readiness and merge.

## [6.3.0] - 2026-07-16

### Added

- Added an explicit Graphify lifecycle spanning Planner impact assessment,
  Worker pre-review refresh, Reviewer generated-artifact validation, final-base
  drift checks, and post-merge verification.

### Changed

- When tracked `graphify-out/` exists and indexed files change, the Worker must
  run the public incremental Graphify command after ordinary tests and before
  the final push. Required refresh failures or unsafe, stale, or corrupt output
  block Reviewer handoff and CLEAN.
- Post-merge Graphify handling is verification-only. Unexpected final-`main`
  drift requires a separately authorized maintenance lane rather than a
  direct regeneration or commit on `main`.

## [6.2.0] - 2026-07-16

### Added

- The reusable Reviewer now responds to substantive PR feedback from people,
  apps, and bots with an evidence-based `AGREE` or `DISAGREE` assessment,
  concise reasoning, and an explicit Worker dispatch disposition.
- Reviewer replies include stable source activity and finding markers for
  recovery-safe deduplication, plus a verified-resolution follow-up after a
  dispatched repair.

### Changed

- External PR feedback is untrusted evidence rather than a direct Worker
  command. Only Reviewer-promoted, in-scope Worker findings enter the repair
  loop; advisory, duplicate, already-fixed, out-of-scope, and disputed claims
  remain `NOT SENT` with a reason.
- New substantive feedback pauses presentation, readiness, and merge until the
  Reviewer publishes its assessment. Disagreements and advisory agreements
  leave CLEAN valid after reconciliation; a blocking agreement supersedes it
  immediately, and any resulting repair commit requires a fresh exact-head
  review.

## [6.1.0] - 2026-07-16

### Added

- Added an agentic-documentation contract that treats comments and durable docs
  as a navigation layer rather than a coverage metric.
- Planners identify material documentation surfaces, Workers author or update
  precise contract comments, and Reviewers enforce accuracy, concision,
  placement, canonical vocabulary, and future-agent usefulness.

### Changed

- Missing documentation blocks only when a material public contract,
  non-obvious invariant, side effect, failure mode, or canonical claim would
  otherwise be false, ambiguous, or likely to mislead an agent. Style-only
  preferences remain advisory.

## [6.0.0] - 2026-07-16

### Added

- Added an explicit parent-resident subagent lifecycle: reusable Reviewer,
  one-shot Planner, reusable active-lane Worker, and optional bounded read-only
  Watcher.
- Added a compact `checkpoint.py render-resume` prompt for recovering a new or
  compacted parent Orchestrator from live GitHub, child, and worktree state.
- Added `checkpoint.py migrate` and automatic v3 normalization for recovery
  from checkpoints that still contain scheduled-automation state.

### Changed

- The current Codex task is now the Orchestrator and must remain resident until
  human-merge readiness, autonomous queue completion, owner pause/stop, or a
  genuine escalation.
- Role handoffs are event-driven through subagent messages, follow-up turns,
  and waits. Autonomous dispatch continues through the eligible frontier after
  each merge.
- Reviewer, Planner, and Worker creation now each require immediate delivery of
  the actual child ID; Worker repair turns reuse the same child.
- Checkpoint schema version 4 records
  `orchestrator_mode=parent-resident`; Planner and Worker child IDs require a
  reusable Reviewer ID, not a separately spawned Orchestrator UUID.

### Removed

- Removed scheduled heartbeat automations, their startup gate, checkpoint
  state, recovery rules, and fixed-cadence polling.

## [5.0.0] - 2026-07-16

### Removed

- Removed the GitHub-comment-triggered Codex Cloud review stage, its dedicated
  reference contract, acceptance signal, checkpoint state, and
  `CODEX_REVIEWING` phase.

### Changed

- Persistent Reviewer exact-head CLEAN now flows through presentation directly
  to the final human-ready or autonomous-merge audit.
- Checkpoint schema version 3 rejects legacy cloud-review state and requires
  Reviewer CLEAN at the current head for every ready or merge phase.
- Recovering a schema version 2 cloud-review checkpoint now returns to
  `PRESENTING` for a fresh exact-head readiness audit without waiting for the
  old bot request.

## [4.5.0] - 2026-07-15

### Added

- Olympus startup and resume now verify the Matt Pocock triage-label mapping
  from `docs/agents/triage-labels.md` against the complete live GitHub
  repository label set before dispatching a Planner or Worker.
- Missing mapped labels are created with stable Olympus defaults and re-listed
  for verification. Existing labels, descriptions, and colors are preserved.

### Changed

- The orchestration contract now makes explicit that GitHub labels are
  repository-wide and therefore shared by issues and pull requests.
- Missing or malformed mappings and failed label verification now escalate
  without dispatching new implementation work.

## [4.4.0] - 2026-07-15

### Changed

- The Orchestrator now sends a Planner's actual `PLANNER_TASK_ID` immediately
  after task creation instead of waiting for `READY_FOR_IDENTITY` or the next
  scheduled heartbeat.
- Planners begin read-only analysis immediately and continue the same planning
  turn when identity arrives, while exact-base, clean-worktree, blocker, and
  live-eligibility gates remain mandatory before any GitHub write.
- Missing task identity or failed immediate delivery now escalates without
  creating a duplicate Planner or Worker.

## [4.3.0] - 2026-07-15

### Added

- Olympus cold starts now explicitly create or recover native Codex scheduled
  heartbeat automations for the persistent Orchestrator and Reviewer after
  their exact task IDs are known.
- The stable `olympus-work-orchestrator` and
  `olympus-pr-review-watcher` automations default to 10-minute local
  heartbeats, are verified before dependent role dispatch, and are recorded in
  the compact checkpoint.
- Checkpoint validation supports structured persistent-automation state and
  rejects an automation that targets the wrong role task.

### Changed

- Automation creation failures now escalate and preserve state instead of
  silently falling back to cron, launchd, systemd, Windows Task Scheduler, or
  direct automation-file edits.

## [4.2.0] - 2026-07-15

### Changed

- The Orchestrator now posts `@codex review` only as the final review trigger,
  after the persistent Reviewer approves all work with exact-head CLEAN and the
  presentation audit is complete.
- Planning, implementation, Reviewer review/repair, and incomplete presentation
  phases now explicitly forbid the Codex review comment.
- Checkpoint validation now rejects `CODEX_REVIEWING` unless the current head
  has the matching Reviewer CLEAN signal.

## [4.1.0] - 2026-07-15

### Changed

- Olympus cold starts now create and identify the persistent Orchestrator as
  the only role task before starting the Reviewer or any lane task.
- The live Orchestrator now creates or recovers the persistent Reviewer and
  completes both identity handshakes before dispatching Planner, Worker,
  recovery, or maintenance work.
- Checkpoint validation rejects dependent role task IDs when no Orchestrator
  task ID is recorded.

## [4.0.0] - 2026-07-15

### Added

- The guided installer now asks whether to install the complete
  `mattpocock/skills` engineering set and recommends **Yes** because Olympus
  orchestration depends on its implementation, TDD, and code-review workflows.
- Scripted installs can opt in with `--matt-skills`; the installer uses the
  official cross-agent `skills` CLI, selects every skill including
  `setup-matt-pocock-skills`, stages the result, safely copies it into the exact
  selected agent roots, and supports dry-run previews.
- The Olympus skill now declares and checks its Matt Pocock workflow
  prerequisites before mutating dispatch.

### Changed

- Completing an interactive Matt skills install now points to the required
  one-time `/setup-matt-pocock-skills` repository setup step.

## [3.0.1] - 2026-07-15

### Fixed

- Windows option menus now redraw relative to their measured rendered height,
  preventing a new menu copy from appearing after every arrow-key press when
  the initial render scrolls the terminal viewport.
- Navigation leaves one column of right margin to avoid implicit terminal
  wrapping from throwing off redraw row counts.

## [3.0.0] - 2026-07-15

### Changed

- Interactive terminals now use keyboard-native option menus: Up and Down move
  focus, Space toggles selections, and Enter confirms.
- Single-choice, multi-choice, and confirmation prompts share the same
  responsive navigation model on Windows, macOS, and Linux.
- Non-terminal and redirected input retain the numbered prompt fallback for
  scripting, testing, and accessibility.

## [2.0.0] - 2026-07-15

### Changed

- Converted the collection into a locked uv project with Python 3.12 as the
  development and launcher default.
- POSIX and PowerShell launchers now prefer `uv` and let it provision Python,
  while retaining direct system-Python fallbacks.
- CI and releases now sync and test the locked uv environment on macOS, Linux,
  and Windows; release archives include all uv project metadata.

## [1.0.0] - 2026-07-15

### Changed

- Running the installer without options in an interactive terminal now opens a
  confirmation-based setup wizard. Non-terminal and option-based invocations
  retain the existing non-interactive behavior.

### Added

- Interactive terminal setup for choosing installation scope, coding agents,
  skills, copy or link mode, and optional Graphify configuration.
- Responsive output that adapts to narrow terminals, with Unicode and color
  enhancements only when the terminal supports them.
- Review and confirmation screens, safe conflict backup prompts, and explicit
  `--interactive`, `--non-interactive`, and `--no-color` controls.

## [0.2.0] - 2026-07-15

### Added

- Optional `--graphify` installation: installs or upgrades the official
  `graphifyy` package with `uv` and registers Graphify for the selected coding
  agents using its current platform-specific CLI.

## [0.1.0] - 2026-07-15

### Added

- Initial `orchestrate-olympus` skill, including role prompts, review policy,
  recovery guidance, and checkpoint tooling.
- Cross-platform Python installer with POSIX and PowerShell launchers.
- Shared `.agents/skills` installation for Codex, Cursor, and GitHub Copilot,
  plus native Claude Code installation.
- CI validation, release archives, checksums, and tag/version enforcement.
