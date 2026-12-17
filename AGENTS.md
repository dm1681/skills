# Agent guide

This repository is a version-controlled collection of agent skills in the open
`SKILL.md` directory format. Each skill is self-contained under
`skills/<name>/` — entrypoint `SKILL.md`, plus optional `references/`,
`scripts/`, and `agents/`. `install.py` (with `install.sh` / `install.ps1`
wrappers) installs them locally, `skills_tui.py` is the interactive dashboard,
`skills_cli.py` provides the PATH-callable `skills` command, and
`scripts/sync-agent-skills.sh` serves cloud sessions.

## Working in this repo

- Environment: `uv sync --locked` (Python 3.12 via uv; 3.9+ fallback).
- `textual` is the one runtime dependency, and only the dashboard needs it.
  Every scripted path must keep working without it — say so plainly instead of
  raising an `ImportError`.
- Validate skills: `uv run python scripts/validate_repo.py`. Errors fail the
  run; warnings are the skill conventions (entrypoint length, "Use when"
  trigger phrasing) — fix those too.
- Run tests: `uv run python -m unittest discover -s tests`.
- For the Cloudflare artifact client, also run
  `node --test tests/cloudflare_artifacts.test.mjs` with Node.js 22 or newer.
- After a change to a script of `3d-modeling`, also run `python tests/m3d_regression.py --human`
  (Blender with MPFB, about a quarter of an hour; `unittest` does not start it).
- Run the required checks before committing. See `RELEASING.md` for versioning and releases.

## Ship policy (interactive sessions)

The owner authorized these steps on 2026-11-19 for sessions where the owner
types the prompts. Once the required checks pass, run them to the end:

1. Commit to `main` and push.
2. Reinstall on this machine when the change touches an installed skill or the
   installer.
3. Remove the branches and worktrees the change left behind.

Cutting a release stays with the owner.

## Gotchas the file tree does not show

- Every install path goes through `install.install_one`, so the rules live in
  one place; the TUI never re-implements install logic.
- The receipt each root carries (`.dm1681-skills.json`) is read back by
  `install.root_status`, which reconciles it against the directory and against
  the collection. It was write-only until then, which is how a removed skill
  stayed in a receipt across two releases. `skills status` / `install.py
  --status` renders that reconciliation, needs no `textual`, and exits `3` when
  something needs updating — not `1` or `2`, which already mean the run failed.
- A vendored skill (`install.VENDORED_SKILLS`) records the SHA256 of its
  upstream bytes with line endings normalised. Editing the copy here instead of
  upstream is drift, and the hash is what makes it visible offline. Re-sync
  upstream first, then update both the copy and its recorded hash. That hash
  covers the frontmatter, so a vendored skill carries no local `version:` key.
  An upstream version is kept as-is and recorded in
  `VendoredSkill.upstream_version`; the validator requires the two to match.
  Vendored skills are exempt from the convention warnings — their entrypoint
  is not ours to shorten.
- Every install records the root it touched in the machine-wide roots index
  (`~/.dm1681-skills-roots.json`), which is what `--status --all` enumerates.
  It is a cache, never a source of truth: the receipts stay authoritative, it
  holds no skill names, and deleting it costs nothing but the next install
  rebuilds the entry. **Any test that runs a real install must redirect the
  home** — `--home` for `install.py`, `$HOME` for `skills_cli`, which has no
  flag — or it writes the test's temp path into the developer's real index,
  where it lingers as a vanished root long after the directory is gone.
- Both external *collections* — `matt-skills` and `pstack` — go through one
  `install.install_upstream`, parameterized by an `UpstreamCollection`. Do not
  add a third by copying it: the fetch is verified three ways (the commit, then
  `git status`, then hashing the bytes on disk because a `.gitattributes` in
  the fetched revision defeats the first two), and a second hand-written copy
  of that is exactly the drift nobody notices. pstack differs only in data —
  it lives in a monorepo, so it carries a `subdir` and a `verify_prefix`, and
  since upstream publishes no tags its pin is a bare commit checked against the
  version its plugin manifest declares.
- A root records which external collection placed which skills, in
  `.skills-external.json` beside the receipt. It exists because a flat skill
  root cannot say where a directory came from, and both collections hide most
  of what they ship (20 of 35, 57 of 58) — so the dashboard's per-row review
  would otherwise offer to unhide skills that row never installed. It also
  makes a name owned rather than merely present, which is what turns a silent
  overwrite of a shared name (`tdd`, `teach` — both collections ship both, and
  disagree) into a stop. Ownership moves to whoever wrote the directory last,
  or the winner's own next update looks like a conflict with itself. The record
  is newer than the installs it describes, so where none exists attribution
  falls back to the collection's marker directory: a check that trusted the
  record alone would fail open on every root an earlier release wrote, which is
  the upgrade path, not an edge case. `--uninstall` clears the record too —
  the conflict message names it as the remedy, so a record nothing could clear
  would make that advice false.
- A skill this collection *forks* from an external one keeps upstream's name
  and is dropped from the upstream install by `SHADOWED_SKILLS`, not by
  `UpstreamCollection.skip`. Skip matches the **first path component** under
  `skills/`, which upstream uses for categories, so a skip entry naming a skill
  matches nothing while looking exactly like it works — `implement` lives at
  `skills/engineering/implement/`, the install reports success, and upstream's
  copy lands anyway. Shadowing matches the flattened skill name. Because a
  shadowed skill is never installed, no other check can see it move: the byte
  verification covers what gets installed. The recorded SHA256 is what closes
  that, and its `ref` must stay a literal — pointing it at `MATT_SKILLS_REF`
  makes the record equal to the thing it checks and prints a `X..X` diff.
- **"Who owns skill N in root R" has exactly one answer, `install.ownership`.**
  Three records can claim a name — the receipt, `.skills-external.json`, and
  the directory itself — plus the visibility choice keyed beside them. Six
  callers used to ask that question inline and each was written against
  whichever records existed at the time, so every one added before the external
  manifest silently began answering about two-thirds of the truth: an uninstall
  reported success while leaving an ownership claim behind, the machine-wide
  report went blind to exactly the collections that collide, and a visibility
  choice made about one collection's `tdd` was re-applied to another's. Ask
  through `ownership()` / `claimed_names()`, and remove through
  `forget_records()`, which clears all three or none. Do not add a seventh
  inline answer.
- **`plugins.json` is reconciled against another program, not against files.**
  Every other section of `--status` compares this checkout to a directory, so
  a test can stage both under `--home`. The plugin section shells out to
  `claude plugin list --json`, which answers about the developer's real
  machine — so any test that reaches `--status` must set
  `SKILLS_PLUGIN_STATUS=off` (the shared `run_installer`/`run_cli`/`run_status`
  helpers do) or it passes or fails on which plugins happen to be installed
  wherever it ran. The reconciliation itself is pure (`plugins_status`) and is
  tested against fabricated probes; only the thin shell-out layer is not.
  `--plugins` derives its commands from those same rows rather than reading
  the CLI a second time, because two readings could disagree and the one that
  installs would be the one nobody saw. It never removes a plugin: an
  undeclared one is reported, since the manifest is a floor for what every
  machine has and not a warrant to delete what someone installed on one of
  them deliberately. See [`docs/plugin-sync.md`](docs/plugin-sync.md).
- **A skill the claude.ai account syncs is never copied into
  `~/.claude/skills`.** `install_one` asks `synced_from_account` first, so
  every install path inherits it; `root_status` reports it as `synced` and a
  leftover copy as `duplicate`. Only the user's own Claude root is affected,
  which is also what keeps a test's staged `--home` from being answered with
  the developer's real account. The marketplace manifest is generated from
  the same `PLUGIN_NAMES` the detection reads, so a renamed plugin cannot be
  published under one name and looked up under another.
- **The work profile is a one-way switch.** `install.PERSONAL_SKILLS` is the
  only list of personal skills, and `ExternalTool.personal` (collected into
  `PERSONAL_TOOLS`) is the only marker for personal external tools;
  `refuse_personal` guards `main`, `install_one` and `install_rea` (so the
  dashboard and `skills` are covered), and the global
  instructions and `--cloud-bootstrap` are refused outright. The sync script
  refuses rather than copying the list, so it cannot drift. Never add a flag
  that clears the marker: deleting it by hand is the deliberate escape.
- The TUI's colour contract (documented at the top of `skills_tui.py`) is
  load-bearing: one hue means one thing, and red is reserved for failure, so a
  healthy run contains none.
- The dashboard separates `YOUR SKILLS` (this checkout's own, diffable,
  installed as copy or link) from `EXTERNAL TOOLS` (placed by their own CLI;
  they honour `--scope` but not `--mode`). Register a new external tool in
  `install.EXTERNAL_TOOLS` and wire it in `SkillsApp.external_installers`; a
  test pins the two together.
- `skills setup-path` cannot run on a machine that has no `skills` command
  yet; bootstrap with `./install.sh --setup-path`, which delegates to the
  same code.

## Cloud sessions and new repos

Cloud/web sessions start from a fresh container without your local skills.
Options, lightest first: follow this repo as a claude.ai plugin marketplace
(`.claude-plugin/marketplace.json`, generated by `scripts/build_marketplace.py`),
a cloud environment setup script, or the per-repo `SessionStart` hook (scaffold one with
`scripts/init-repo.sh <target-repo>`). See
[`docs/cloud-skills-sync.md`](docs/cloud-skills-sync.md).

## Global (user-level) instructions

`global/AGENTS.md` holds instructions that apply to every project, not just
this repo. Installing them is opt-in and writes two pointer files that chain
back here, so this checkout stays the single source of truth:

    ~/.claude/CLAUDE.md  ->  ~/.agents/AGENTS.md  ->  <repo>/global/AGENTS.md

Install with `./install.sh --global-instructions`; both pointer files are
backed up before being replaced. Use `--global-instructions copy` for agents
that do not resolve `@path` imports and for machines without this checkout.
The `SessionStart` sync script honours `AGENT_GLOBAL_INSTRUCTIONS=link|copy`,
forcing `copy` when it installs from a temporary clone.

The shared Linear rules live in `global/AGENTS.md` and their procedure in the
`linear-tracking` skill; see
[`docs/linear-workflow.md`](docs/linear-workflow.md) for per-repo mapping and
[`docs/agent-support.md`](docs/agent-support.md#global-instruction-loading) for
instruction-loading gaps. Skill discovery alone does not load global guidance.

For [retrospectives in Codex and Claude Code](README.md#retrospectives-in-codex-and-claude-code),
install the skill and pass `--codex-guidance` with `--global-instructions`.
Codex receives `## Continuous improvement` and `## Stay on goal` in one
managed block. Keep both sections independent of agent-specific settings.

## Conventions

- `AGENTS.md` is the single source of agent guidance; `CLAUDE.md` imports it
  (`@AGENTS.md`) so Claude Code and other agents share the same content. Edit
  `AGENTS.md`, never duplicate into `CLAUDE.md`.
- Update `docs/agent-support.md` and the installer mapping together when agent
  skill-directory conventions change.

## Review agents

An agent performing a review — pull request, code, or document — announces
itself before it starts. Post a "review started" comment on the review target
before reading the diff or forming any findings (or say it in the session
output when the target has no comment surface), stating who is reviewing, the
exact revision under review (full head SHA for a PR), and that findings will
follow in a later comment. One start comment per review round; when
re-reviewing after new commits, post a fresh start comment naming the new head
SHA instead of editing the old one, so the thread records every round.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).
