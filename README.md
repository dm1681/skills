# skills

Version-controlled agent skills for use across machines and coding agents.
The repository uses the open `SKILL.md` directory format and keeps each skill
self-contained under [`skills/`](skills/).

## Included skills

| Skill | Purpose |
| --- | --- |
| `cloudflare-artifacts` | Upload completed artifacts to the Cloudflare library and return verified public URLs and GitHub-ready Markdown links. |
| `olympus-report-progress` | Report a repository checkout and append a session update to a running Olympus server, from any repository. |
| `asd-ste100` | Write clear, explicit technical updates using Simplified Technical English principles. |
| `ponytail` | Minimize unnecessary code by reusing existing code, the standard library, and native platform features. |
| `space-domain-awareness` | Reduce observations, fit and propagate orbits, associate tracks, and triage maneuvers and anomalies with explicit uncertainty. |
| `flow-diagrams` | Draw flowcharts and block diagrams as interactive Catppuccin pages whose shapes, colours and arrows carry defined meanings. |
| `semantic-pr-review` | Explain a pull request as a source-verified semantic hierarchy and interactive flowchart. |
| `council` | Put one brief to Codex, Claude and Gemini at extra-high effort, read-only and in parallel, and weigh their independent advice before acting. |
| `orient` | Answer where are we, how did we get here and where are we going in a thread, at the altitude of the goal rather than the last commands. |
| [`repo-memory`](skills/repo-memory/SKILL.md) | Recall decisions, capture corrections and check project guidance against evidence. |
| [`retrospective`](skills/retrospective/SKILL.md) | Capture a useful lesson, trace a repeated mistake or review a project's history. |
| `viz-driven-dev` | Build the plot, overlay, or video that would show a feature's effect before implementing it, then regenerate it from real output. |
| `linear-tracking` | Track work on a Linear issue: resume, claim, state and label changes, handoff, and the fallback when Linear cannot be reached. |
| `wow-addon-dev` | Build, debug, package, and publish retail World of Warcraft addons under the taint and secret-value fences. |
| `3d-modeling` | Build realistic 3D models in Blender, from a reference image or dimensions, on licence-clean bases, and prove them with measured checks. |
| `character-measurement` | Gate each stage of a 3D character against its reference art with calibrated silhouette, proportion, face and regression scores, and dispatch specialist agents at what fails. |
| `character-builder` | Build a 3D character from reference art toward a goal and budget without supervision, stopping only at a defined end state (done, stopped or waiting on the user). |

## Cloudflare artifact publishing

`cloudflare-artifacts` publishes a completed file or static browser build to the
existing Cloudflare artifact library. Each upload receives its own lasting
public URL, works without a VPN or browser session, and leaves earlier
artifacts intact. The bundled Node.js client verifies the public entry point
before returning its URL and Markdown link.

The skill is portable across agent hosts and needs Node.js 22 or newer, with no
npm dependencies. Configure an upload-only key through
`ARTIFACT_PUBLISH_TOKEN_FILE` or a secret-store-injected
`ARTIFACT_PUBLISH_TOKEN`; credentials are never included in this repository.
Read the skill's [credential guide](skills/cloudflare-artifacts/references/credentials.md)
when preparing another host. Posting a link to GitHub uses the agent's existing
GitHub access and the user's authorization for that issue.

## Semantic PR review

`semantic-pr-review` turns one pull request into an architectural walkthrough
and a self-contained interactive flowchart instead of a file-by-file diff
summary. It pins the immutable head SHA, derives semantic layers from
responsibilities rather than directories, and records every runtime handoff
with its transferred DTOs, optionality, containers, and evidence.

The skill is deliberately host-neutral. It uses any available read-only GitHub
integration, CLI, or local Git ref, and it requires no companion skill or
visualization surface: filesystem access, Python 3, Git, and a browser are
enough. A code graph such as Graphify is used only as an optional navigation
fast path, never as a source of truth.

Every rendered code excerpt, label, and link is derived from the analyzed Git
blob by the bundled scripts rather than hand-copied:

```sh
python3 <skill-root>/scripts/scaffold_pr_explorer.py --data pr-model.json \
  --output pr-54-dispatch-explorer.html --repo-root /path/to/repo --source-ref <head-sha>
python3 <skill-root>/scripts/verify_pr_explorer.py pr-54-dispatch-explorer.html \
  --source-repo /path/to/repo --source-ref <head-sha> --strict
```

The page draws in the same visual language as `flow-diagrams` and
`codebase-onboarding` — shape and colour say what a node does, systems are its
containers, and a corner mark says what the PR changed.

Strict verification compares every preview byte-for-byte with its Git blob and
fails closed when a link, label, or editor target drifts from the analyzed
snapshot. Editor deep links are emitted only for a worktree whose `HEAD` and
source bytes match that snapshot exactly.

## Character measurement

`character-measurement` replaces eyeballing in a 3D character pipeline with
gates: a locked render shot, a fixed command, a calibrated threshold and a
verdict saved with its evidence, at each stage from generated mesh through
cleanup, texture and rig. Its scripts solve the camera onto the reference's own
silhouette, score silhouette, proportions and face likeness at full-body and
head scale, and turn before/after renders into LPIPS heatmaps whose allowed
change is the noise measured on that run.

Thresholds come only from 2D reference art or a tolerance the user sets: the
meshes are what the gates judge, so they never calibrate anything. A metric the
art cannot calibrate stays report-only. The skill also defines specialist
subagents (shape, face, repair, texture, colour, materials, hair, rig,
expression, lighting, scene, verifier) and ships a Workflow template that loops
gate, plan, fix and verify. Scripts run through `uv run`, which installs their
dependencies, CUDA PyTorch included, from inline metadata; renders need Blender.

## 3D modeling

`3d-modeling` gives any agent a technical artist's method and instruments for
people, props, hard-surface objects, creatures, clothing and environment
pieces, without Character Creator. Its one command, `scripts/m3d.py`, solves the
camera behind a reference picture, fits a build script's dimensions or a
MakeHuman/MPFB face, body and pose to it, recovers the photo's light, dresses the
figure, renders through fixed cameras, measures what is off and by how much,
audits geometry, contact, UVs, materials and rig, tests the range of motion,
checks the licences of what went in, and re-imports what it exports.

It needs Blender and is tested on 5.1; the image commands get their Python packages
through `uv`, after `m3d.py setup` has listed them and the user agreed. People
need the MPFB extension. Its likeness figures come from rendered people whose
true shape is known, not from photographs.

`m3d.py selftest` proves on a new machine that the instruments work there. The full
regression suite stays in this repository, as `tests/m3d_regression.py`: run it with
`--human` after a change to any of the skill's scripts.

## Character builder

`character-builder` turns reference art into a built 3D character while the
user is away. It writes a brief from the project's defaults instead of asking
questions, picks a route by deliverable (likeness only, rigged and animated, or
face rig), generates, measures with `character-measurement`, improves the
largest gap first, rigs and animates, and reports milestone sheets as it goes.
It stops only at `DONE`, `STOPPED` (budget or a plateau) or `WAITING` (a step
only the user can do), written on the first line of the run's `status.md`, so a
`/goal` naming the skill ends cleanly. Its playbook records what moved likeness
in past builds and what did not.

## WoW addon development

`wow-addon-dev` covers retail World of Warcraft addons: Lua 5.1 in a sandbox,
the event and widget model, TOC manifests and SavedVariables, and the two
independent security fences — long-standing taint and combat lockdown, plus the
Midnight-era secret values that make combat state displayable but not readable.

The skill leads with verification rather than recall. It requires confirming the
live client build (`/dump select(4, GetBuildInfo())`) before writing a TOC and
checking the current patch's API changes on `warcraft.wiki.gg`, because this
domain rewrites itself every patch. Feasibility triage comes before design, so
an idea that modern retail no longer permits is rejected early instead of
half-built.

`assets/skeleton/` scaffolds a loadable addon, and the bundled checker validates
the manifest before the client ever launches:

```sh
python3 <skill-root>/scripts/check_toc.py path/to/AddOns/MyAddon
```

It catches folder/TOC name mismatches, malformed Interface versions, missing
listed files, and invalid SavedVariables names. It cannot tell you whether the
Interface number is current — only the in-game build check can.

## Olympus progress reporting

`olympus-report-progress` reports where an agent session happened and what it
did to a running [Olympus](https://github.com/dm1681/Olympus) server: it upserts
the Repository Checkout, resolves the Olympus Project for that repository, and
appends a short Session Update.

The skill is **vendored** from the Olympus repository
(`.claude/skills/olympus-report-progress/SKILL.md`, commit `252f467`) rather
than authored here. Olympus skills are normally thin wrappers over versioned
repo docs; this one is the documented exception, because the sessions that most
need it run in *other* repositories where those docs do not exist, so it states
its whole spec inline. That is also why its `SKILL.md` is far over this repo's
150-line entrypoint budget and why `validate_repo.py` warns about it: nothing in
it can be replaced by a link an off-repo agent cannot follow.

Being a second copy, it drifts. A change to the Olympus Agent Interface — MCP
tool names, `/api/agent/v1` request or response shapes, Session Update fields —
lands upstream first; re-copy the file afterwards and update the commit named in
the note at the top of `SKILL.md`.

It needs a reachable Olympus server and nothing else. It prefers an MCP adapter
registered as `olympus` and falls back to plain HTTP against
`$OLYMPUS_BASE_URL/api/agent/v1/...`, so it is fully usable with no MCP server
configured; this installer does not register one. Registering the adapter is a
manual, optional step in your own agent configuration.

## Ponytail

`ponytail` makes the smallest change that fully solves a coding task: map
what the change must reach, skip speculative requirements, reuse existing code,
reach for the standard library and native platform features, then write the
minimum implementation that works. It offers
`lite`, `full` (default), and `ultra` levels while preserving validation,
security, accessibility, and explicitly requested behavior.

The core instruction skill is vendored from
[DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail/tree/9cc65d03aa2da1db7121b912d03596409ee340b8/skills/ponytail)
at commit `9cc65d03aa2da1db7121b912d03596409ee340b8`, with its MIT license
included. Its upstream contents are pinned in `install.VENDORED_SKILLS` for
offline drift detection; the provenance note in `SKILL.md` explains re-syncs.
See [provenance, vetting, and validation](docs/ponytail.md) for the import scope
and known instruction limitation.

Install it through the existing installer:

```sh
./install.sh --skill ponytail
```

Then ask the agent to use `ponytail` for a coding task. This portable skill
requires no runtime dependencies. Automatic activation hooks and companion
commands such as `ponytail-review` are part of the upstream plugin, which is
installed separately.

## Install

Run the installer without options to open the dashboard:

```sh
./install.sh
```

Every skill appears as a row carrying its live state — not installed, up to
date, or differing from this checkout — beside a sidebar holding the view
filter, the destination, and copy/link mode. Keys: `↑`/`↓` to move, `Space` to
select, `Enter` for the `SKILL.md` preview, `V` to filter the list, `S` to
switch between a repo-level and a machine-wide install, `M` between copy and
link, `I` to install, `G` for the guided flow, `Q` to quit. A skill that already
exists and differs is never replaced silently: it asks first, then moves the old
copy into an adjacent `.skills-backups/` directory.

### Guided mode

`skills install` into a destination for the first time — one with no
`.dm1681-skills.json` receipt — opens a four-step flow instead: where to
install, which skills, copy or link, then a review that spells out every write
and backup and states plainly that nothing has been written yet. The sidebar
becomes a step rail; nothing else about the layout moves. Press `G` to switch
modes at any time, or force either with `skills install --guided` /
`--no-guided`.

A bare `skills` never starts there. It means "show me what I have", so it
always opens the dashboard, even in a directory nothing has been installed
into — which is precisely where being walked through an unrequested install
was least welcome.

### What the colours mean

Colour is information, not decoration, and one hue means one thing everywhere:

The four hues a state can take run along one valence ramp:

```
grey  ──▶  green  ──▶  peach  ──▶  red
nothing    a gain     destructive   failure
happens               (recoverable)
```

| Hue | Meaning |
| --- | --- |
| mauve | your selection, focus, and the active step — never data |
| grey | up to date; selecting it writes nothing |
| green | an install; a write that only adds, and nothing existing is lost |
| peach | a replacement *or* a removal; the old copy is backed up first |
| red | failure, so a healthy run is provably red-free |
| teal | a location — paths, roots, scope |
| yellow | allowed, but probably not what you want |
| blue | a version that is settled — it matches, or it is the only one there is |

A skill's state is painted in the colour of the *consequence* of selecting it,
so the hue carries unchanged from the state pill to the action verb to the
review step. Counting the peach tells you how many overwrites and removals are
queued — and an aggregate is green only when the promise holds of the whole
plan, so one removal in it turns the total peach.

The dashboard needs a real terminal. A pty-based shell — Git Bash or mintty on
Windows — hides the terminal from Python, so run `install.ps1` from PowerShell
or Windows Terminal there. A bare run with no usable terminal installs nothing
and explains what to pass instead, rather than defaulting to every skill in
every root.

Skills that declare `global_default: false` in their `agents/openai.yaml` are
labelled `repo-level only` on their tile. `wow-addon-dev` and
`olympus-report-progress` are the two: a narrow, domain-specific skill, and
one that does nothing without a server you may not run, should not reach
every unrelated session.

On Windows PowerShell:

```powershell
.\install.ps1
```

Both launchers prefer `uv`, which automatically uses or provisions Python 3.12
and syncs the locked environment — including Textual, which the dashboard needs.
If `uv` is unavailable, they fall back to an installed Python 3.9 or newer;
without Textual there, naming skills on the command line still works and the
installer says so rather than failing with a traceback.

The default destination is a user-scoped copy into every skill root:
`~/.agents/skills`, the shared location supported by Codex, Cursor, GitHub
Copilot, Gemini CLI, and Antigravity, and `~/.claude/skills`, which Claude Code
reads instead of the shared directory. Antigravity reads the shared directory at
user scope only once it is registered as a skill source there; see
[`docs/agent-support.md`](docs/agent-support.md).

Passing installer options keeps the command non-interactive, which makes it
safe for scripts and CI. Use `--interactive` to open the dashboard with preset
options, or `--non-interactive` to explicitly suppress it. `--graphify`,
`--rea`, `--matt-skills`, `--pstack`, and `--target` are scripted-only; combining them
with `--interactive` is an error rather than a silent no-op.

### Run it from any directory

Install the launcher once and the collection follows you into every project:

```sh
./install.sh --setup-path             # writes ~/.local/bin/skills (+ skills.cmd)
./install.sh --setup-path --add-path  # ...and puts that directory on PATH
```

Then open a new terminal. Go through `./install.sh` rather than `skills
setup-path` on a machine that does not have the command yet: `setup-path` is
what *creates* `skills`, so asking a fresh clone to run it is circular. Both
spellings do the same work — the installer delegates to the same code — and
`skills setup-path` is the right one once the command exists, for example after
moving the checkout. Without `uv`, `python3 skills_cli.py setup-path` works too.

From then on, in any repository:

```sh
cd ~/code/some-project
skills                    # dashboard, targeting this directory
skills install NAME       # repo-level install, no paths to type
skills install NAME --user  # machine-wide instead
skills list               # what this collection ships
skills where              # path to the checkout the shims point at
skills status --user      # what is installed here, and what needs updating
skills status --all       # every root on this machine, project and user alike
skills uninstall NAME     # remove it, backing the old copy up first
```

`skills install` defaults to a repo-level install of the current working
directory, writing `./.agents/skills/NAME` and `./.claude/skills/NAME`. Naming
no skill opens the dashboard; naming one skips it entirely, so the command stays
usable in scripts and over SSH. Installing a `global_default: false` skill with
`--user` prints a note first, since those are meant to stay repo-level.

On Windows the shims are written as an extensionless `skills` for Git Bash and
`skills.cmd` for PowerShell and cmd.exe. `--add-path` edits the current user's
registry environment rather than calling `setx`, which silently truncates any
`PATH` longer than 1024 characters. Re-run `skills setup-path` after moving the
checkout: each shim hard-codes the path it was generated from.

Install for every supported agent family. This is the default, and writes one
shared copy to `.agents/skills` and one Claude-specific copy to
`.claude/skills`:

```sh
./install.sh
```

Narrow the install with `--agent` when you want only one root. Note that a
shared-only install is invisible to Claude Code, which reads `.claude/skills`
and never `.agents/skills`:

```sh
./install.sh --agent universal
```

Useful options:

```text
--agent universal|codex|cursor|copilot|gemini|antigravity|claude|all
                             defaults to all: every skill root, so the
                             install is visible to whichever agent you use
--scope user|project         scripted installs only; the dashboard switches
                             scope with the `s` key instead
--project-dir PATH
--skill NAME                 repeatable; defaults to all skills
--mode copy|link             copy is the cross-platform default
--curated-skills             install the supported local Matt-derived subset
--matt-skills                compatibility alias for --curated-skills
--no-matt-skills             skip Matt Pocock skills (the default)
--matt-ref REF               retired; update curated fork source deliberately
--pstack                     install all pstack skills for chosen agents
--no-pstack                  skip pstack skills (the default)
--pstack-ref REF             tag, branch, or commit of cursor/plugins to
                             install pstack from; defaults to the pinned
                             revision
--graphify                   install/upgrade Graphify and register its skill
--rea                        register REA (pinned npx rea-agents) and its skill;
                             machine-wide, refused on the work profile
--global-instructions [link|copy]
                             install global/AGENTS.md as user-level guidance
                             in ~/.agents/AGENTS.md and ~/.claude/CLAUDE.md
--codex-guidance             with --global-instructions, copy Continuous improvement
                             and Stay on goal into Codex user instructions
--cloud-bootstrap            register the cloud SessionStart hook and exit,
                             installing nothing; for a cloud environment's
                             setup script, which runs before anyone can choose
--interactive                force the dashboard open
--non-interactive            never open it; installs EVERY bundled skill unless
                             --skill narrows it, narrow ones included
--target PATH                override the resolved skills directory
--force                      replace an existing differing skill after backup
--dry-run
--list
```

Examples:

```sh
# Install all skills for Claude Code.
./install.sh --agent claude

# Install one skill only.
./install.sh --skill semantic-pr-review

# Install shared skills into a repository.
./install.sh --scope project --project-dir /path/to/repo

# Link a checkout so local edits are immediately visible to Codex/Cursor/Copilot.
./install.sh --mode link --force

# Preview an update without changing files.
./install.sh --agent all --force --dry-run

# Install this collection plus Graphify for shared agents and Claude Code.
./install.sh --agent all --graphify

# Install the supported repository-owned Matt-derived subset.
./install.sh --agent all --curated-skills

# Install this collection plus REA for every agent REA detects.
./install.sh --agent all --rea

# Install both into one project's Codex skill directory.
./install.sh --agent codex --scope project --project-dir /path/to/repo --graphify
```

### Global (user-level) instructions

Skills are per-task; `global/AGENTS.md` holds guidance that applies to every
project. Installing it is opt-in and writes two small pointer files, so this
checkout stays the single source of truth:

    ~/.claude/CLAUDE.md  ->  ~/.agents/AGENTS.md  ->  <repo>/global/AGENTS.md

```sh
# Point both home files at this checkout; later edits apply without reinstalling.
./install.sh --global-instructions

# Write the text into ~/.agents/AGENTS.md instead, for agents that do not
# resolve @path imports or machines without this checkout.
./install.sh --global-instructions copy
```

Whatever is already at those paths is moved into `~/.skills-backups/` first,
and reruns that would not change anything report `unchanged`.

The shared instructions include [Linear work tracking and handoffs](docs/linear-workflow.md);
their procedure is the `linear-tracking` skill, installed like any other skill.
Add a verified project mapping to each target repo's `AGENTS.md`; connector
access is configured separately per device. Check the
[instruction-loading matrix](docs/agent-support.md#global-instruction-loading):
the two installed files are not automatically discovered by every agent, and
copy mode alone does not fix a discovery gap.

### Retrospectives in Codex and Claude Code

Use [repo-memory](skills/repo-memory/SKILL.md) to look up a past decision
before work and keep useful corrections in the project's own documentation.
It can follow Graphify links when available. Its Python helper searches
tracked Markdown directly, including examples that only appear in table
rows. Ask "What did we decide about retries?" or "Audit the timeout guidance
for contradictions without editing files." No graph service is required.

Install both skills and enable the shared habit on a personal
machine. Use `./install.ps1` on Windows.

```sh
./install.sh --agent codex --agent claude --skill retrospective --skill repo-memory --global-instructions copy --codex-guidance
```

The [continuous improvement rule](global/AGENTS.md#continuous-improvement)
asks agents to reflect briefly after substantial work and skip empty reports.
Use focused mode after a recurring mistake. For a larger review, ask
"Run a deep retrospective on the last five merged changes. Give me the
biggest source of rework and the evidence for it."

The [Stay on goal rule](global/AGENTS.md#stay-on-goal) asks which decision
extra work would change. After a side question, the agent returns to the
user's goal and carries the next step into any handoff.

Claude Code gets the full shared instructions. Codex gets both sections
in one managed block alongside its existing instructions. Repeat the command
when the guidance changes, even in link mode. To update a changed skill
copy, review `--dry-run` before adding `--force`. Verify the rule and the
skill in a fresh session outside this repository. No timer or CI job runs.

`uv` is recommended; Python 3.9 or newer can be used as a fallback. Existing
differing installations are never overwritten silently. With `--force`, the
old directory is moved into an adjacent `.skills-backups/` directory (outside
the scanned skills root) before the new version is installed.

### Curated Matt-derived skills

The supported Matt-derived subset is owned and versioned in this repository.
Choose its skills under YOUR SKILLS or use `./install.sh --curated-skills`.
`--matt-skills` remains a compatibility alias; `--matt-ref` is retired. Existing
unrelated installs are preserved. See [curation and migration](docs/matt-pocock-skills.md).

### Optional pstack skills

[`pstack`](https://github.com/cursor/plugins/tree/main/pstack) is a Cursor
plugin shipping rigorous agent workflows (`poteto-mode`, `architect`,
`interrogate`, `why`) and 24 `principle-*` skills. No skill in this collection
requires them, so nothing installs them by default and nothing prompts for a
third-party download. Like graphify and matt-skills, pstack appears as a row
under the dashboard's **External tools** group, which fetches it only when
selected.

Opt in explicitly with `--pstack`. It needs `git` and nothing else, and runs
the shared pinned fetch, byte verification, and copy machinery —
one implementation, parameterized. Two differences follow from pstack living
inside a monorepo: the byte check is scoped to `pstack/`, and discovery is
rooted at `pstack/skills/` so a sibling plugin can never be picked up.

`cursor/plugins` publishes no tags, so the pin is a bare commit with nothing
readable in it. The plugin's own manifest supplies the readable half:
`PSTACK_VERSION` records the release that commit ships, and a default install
stops if the two have come apart. Track upstream instead with `--pstack-ref
main`, or pin an exact commit by passing its SHA.

pstack and `mattpocock/skills` both ship `tdd` and `teach`, and mean different
things by them. A skill root is one flat directory, so the second install stops
and names the conflict rather than letting one silently replace the other;
`--force` accepts the replacement and backs the old copy up, and `--uninstall`
clears the other copy's claim if you would rather remove it. 57 of pstack's 58
skills install hidden from the model — each collection's dashboard row unfolds
the skills that collection installed, or `--enable-skill NAME` from a script.

After installation, run `/setup-pstack` once inside the target repository. See
[`docs/pstack.md`](docs/pstack.md) for what is installed, what is deliberately
left out, and where being a Cursor plugin shows.

### Optional Graphify installation

Graphify is reachable two ways: as a row in the dashboard's **External tools**
group, or with `--graphify` for a scripted run. Both are opt-in and both end up
in the same place; the flag exists so CI never has to open a UI.

The dashboard lists it apart from this collection's own skills on purpose. A
bundled skill is a folder in this checkout, so the dashboard can diff it and
tell you whether it is up to date. An external tool is somebody else's package:
it follows your scope choice, ignores copy/link because its own installer
decides the shape, and reports only `NOT INSTALLED` or `PRESENT` — never `UP TO
DATE`, which would be a guess. Selecting one that is already present offers
`update`, since re-running its installer upgrades rather than doing nothing.
What it writes is not included in the review screen's write and backup counts,
and the review says so.

`--graphify` is an explicit opt-in to third-party software installation. It
requires [`uv`](https://docs.astral.sh/uv/) and runs:

```sh
uv tool install --upgrade graphifyy
graphify install --platform <selected-platform>
```

The package is `graphifyy` (two “y” characters); the installed command is
`graphify`. Project-scoped installs add `--project`. The installer uses
Graphify's generic `agents` platform for the shared `.agents/skills` target and
uses the explicit `codex`, `cursor`, `copilot`, `gemini`, `antigravity`, or
`claude` platform when that
agent was selected. See [`docs/graphify.md`](docs/graphify.md) for the exact
command matrix and boundaries.

### Optional REA installation

[REA](https://github.com/morluto/rea) gives agents reverse-engineering tools
for shipped binaries, Electron apps, APKs, firmware and network captures. It
is an External tools row in the dashboard, or `--rea` in a script. Both run
REA's own setup at a pinned version:

```sh
npx -y rea-agents@<pinned> setup --all-detected --yes
```

That registers REA's MCP server and installs its `reverse-engineer-anything`
skill. REA owns both, so the skill is not vendored here. `--rea` needs `npx`
(Node.js 22.19+), is machine-wide only, never installs Hopper, and is refused on
a work-profile machine. See [`docs/rea.md`](docs/rea.md) for the agent mapping
and boundaries.

## Checking what needs updating

`skills status` reconciles three things that can disagree: the receipt each
destination was installed with, the directory as it stands now, and the skills
this checkout actually ships. Comparing any two of them is what let a skill
removed from the collection sit in a receipt across two releases without
anything noticing.

```bash
skills status --user             # the machine-wide roots
skills status                    # this project's roots
skills status --user --check-origin   # ...and whether the checkout itself is behind
./install.sh --status            # same answer with no `skills` command yet
```

It reports one state per skill per root:

| State | Meaning |
| --- | --- |
| `current` | installed and identical to this checkout |
| `drifted` | installed but the copy differs — reinstall to update |
| `missing` | the receipt records it, but nothing is on disk |
| `orphan` | the receipt records it, but the collection no longer ships it |
| `untracked` | on disk and current, but absent from the receipt |
| `mode` | contents match, but a copy sits where the receipt says link (or vice versa) |

A skill that is both untracked and different reports `drifted`: being absent
from the receipt is bookkeeping, and the difference is the thing a reinstall
would fix.

Two checks look past this checkout. Vendored skills — copies of files this
repository does not own — carry the SHA256 of their upstream bytes, so editing
the copy here instead of upstream is caught with no network and no second
checkout; the hash is taken over content with line endings normalised, because
a CRLF checkout would otherwise read as drift on Windows and nowhere else.
`--check-origin` fetches and reports whether the checkout is behind its remote,
which is worth knowing before believing anything above it: every skill can
match a source that is itself three commits stale.

A `plugins` section reports the same reconciliation for Claude Code plugins,
in both the scoped and the `--all` view — they are installed per machine and
never per skills root, so narrowing to one directory does not narrow them.
`SKILLS_PLUGIN_STATUS=off` drops it. See
[Claude Code plugins](#claude-code-plugins) below.

The command needs no `textual` and no terminal, so a `SessionStart` hook or a
CI job can gate on it. It exits `0` when there is nothing to do and `3` when
there is — deliberately not `1` or `2`, which already mean the run itself
failed, so a caller can tell "there is drift" from "the check broke".

## Claude Code plugins

Skills are files in this checkout. Claude Code **plugins** are installed by
Claude Code's own CLI, so they drift independently — and copying
`~/.claude/settings.json` between machines does not fix that: `enabledPlugins`
does not install anything from an external source, and half the file names a
path or a platform.

`plugins.json` declares the marketplaces and plugins every machine should
have, and one command closes the gap:

```sh
skills plugins             # install what is missing, register any marketplace
skills plugins --dry-run   # print the `claude` commands, run none of them
./install.sh --plugins     # same, with no `skills` command yet
```

`skills status` reports the same reconciliation alongside the skills, so one
command answers "is this machine current" for both halves. An undeclared
plugin is reported as `untracked` and never removed. See
[`docs/plugin-sync.md`](docs/plugin-sync.md).

## Sync on another machine

Clone and install from a checkout:

```sh
git clone https://github.com/dm1681/skills
cd skills
uv sync
./install.sh --agent all
skills plugins
```

To pin a machine to a release, check out its tag first:

```sh
git checkout v8.1.0
./install.sh --agent all
```

## Work machines

Mark a work machine once, before its first install:

```sh
./install.sh --set-profile work
./install.sh --non-interactive --agent codex
```

The marker (`~/.dm1681-skills-profile`) makes every later install on that
machine work-safe, with no flag to remember:

- personal skills (`install.PERSONAL_SKILLS`: `3d-modeling`, `character-builder`,
  `character-measurement`, `cloudflare-artifacts`, `council`,
  `olympus-report-progress`,
  `wow-addon-dev`) are
  skipped by a default install
  and refused when named, from the installer, the dashboard and `skills`;
  the dashboard and guided wizard hide them (and the global instructions) and
  say why;
- `--global-instructions` and `--cloud-bootstrap` are refused, because the
  global file names personal accounts and machines;
- `scripts/sync-agent-skills.sh` refuses to run.

`DM1681_SKILLS_PROFILE=work` switches the profile on for one shell; nothing
switches it off except deleting the marker file by hand.

## Cloud sessions (agent-agnostic)

Cloud/web sessions run in a fresh, ephemeral container that does not carry your
local user-scope skills.

The lightest way to cover a whole cloud **environment** is three lines in its
**Setup script** field, which never need editing again:

```bash
rm -rf /opt/agent-skills
git clone --depth 1 https://github.com/dm1681/skills /opt/agent-skills || true
/opt/agent-skills/install.sh --cloud-bootstrap || true
```

`--cloud-bootstrap` installs no skills. It registers a user-scope `SessionStart`
hook ([`scripts/cloud-session-start.sh`](scripts/cloud-session-start.sh)) that,
on a session where none of these skills are installed, hands the agent the
catalog and the exact install commands and tells it to ask you first. A setup
script runs before anyone is present to consult, so choosing there means
choosing for you; choosing in the session puts it back where it belongs. Silence
it for good with `touch ~/.claude/.skills-cloud-declined`, or for an environment
with `AGENT_SKILLS_CLOUD_OFFER=off`.

For an environment where nobody will answer — CI, say — install a fixed set
instead. The agent-neutral installer
[`scripts/sync-agent-skills.sh`](scripts/sync-agent-skills.sh) copies these
skills into every agent's skill root (`~/.claude/skills` for Claude Code and the
shared `~/.agents/skills` for Codex/Cursor/Copilot) so whichever agent runs the
session discovers them. A Claude Code `SessionStart` hook
([`.claude/hooks/session-start.sh`](.claude/hooks/session-start.sh), registered
in [`.claude/settings.json`](.claude/settings.json)) runs it in web sessions;
other agents can invoke the same installer from their own startup hook.

To set another repo up the same way in one step, run
[`scripts/init-repo.sh <target-repo>`](scripts/init-repo.sh) from a checkout of
this repo. It copies the machinery, vendors the skills, and scaffolds shared
`AGENTS.md` + `CLAUDE.md` guidance (`CLAUDE.md` is a one-line `@AGENTS.md` import
so both agents share one source of truth). See
[`docs/cloud-skills-sync.md`](docs/cloud-skills-sync.md).

## Agent directory policy

The installer deliberately prefers `.agents/skills` wherever an agent supports
it. See [`docs/agent-support.md`](docs/agent-support.md) for the path matrix and
primary documentation links.

## Develop and validate

```sh
uv sync --locked
uv run python scripts/validate_repo.py
uv run python -m unittest discover -s tests -v
```

See [`RELEASING.md`](RELEASING.md) for the version and release process.

Install Simplified Technical English with `./install.sh --skill asd-ste100`.
See [ASD-STE100 provenance and usage](docs/asd-ste100.md).
