# Agent guide

A version-controlled collection of agent skills in the open `SKILL.md` format.
Each skill is self-contained under `skills/<name>/`: `SKILL.md`, plus optional
`references/`, `scripts/` and `agents/`. `install.py` (wrapped by `install.sh`
and `install.ps1`) installs them, `skills_tui.py` is the dashboard,
`skills_cli.py` is the `skills` command, and `scripts/sync-agent-skills.sh`
serves cloud sessions.

## Working in this repo

- Environment: `uv sync --locked` (Python 3.12 via uv; 3.9+ fallback).
- Run these before committing:
  - `uv run python scripts/validate_repo.py`. Fix its warnings too.
  - `uv run python -m unittest discover -s tests`.
  - For the Cloudflare artifact client,
    `node --test tests/cloudflare_artifacts.test.mjs` (Node.js 22 or newer).
  - For a script of `3d-modeling`, `python tests/m3d_regression.py --human`
    (Blender with MPFB, about a quarter of an hour).
- Versioning and releases: `RELEASING.md`. A changed skill needs its own
  `version:` bumped; then run `scripts/build_marketplace.py`.
- After adding a skill or changing its description, install it, then run
  `python scripts/try_skill.py <skill> "<request>"` with a request in the owner's
  words that does not name the skill. Fix the description until it is picked.
- For questions about the code, `graphify query "<question>"` is cheaper than a
  wide search when `graphify-out/graph.json` exists.

## Ship policy (interactive sessions)

The owner authorized these steps on 2026-11-19 for sessions where the owner
types the prompts. Once the required checks pass, run them to the end:

1. Commit to `main` and push.
2. Reinstall on this machine when the change touches an installed skill or the
   installer.
3. Remove the branches and worktrees the change left behind.

Cutting a release stays with the owner.

## Rules the code does not show

The reasons are in [`docs/maintainer-notes.md`](docs/maintainer-notes.md). Read
the matching note before changing the installer, status report or dashboard.

- Tests never touch the real machine. One that runs an install redirects the
  home (`--home` for `install.py`, `$HOME` for `skills_cli`). One that reaches
  `--status` sets `SKILLS_PLUGIN_STATUS=off`.
- Every install goes through `install.install_one`, and every external
  collection through `install.install_upstream`. Do not write a second copy of
  either.
- Ask who owns a skill only through `install.ownership()` or `claimed_names()`,
  and remove records only through `forget_records()`.
- Do not edit a vendored skill (`install.VENDORED_SKILLS`) here. Change it
  upstream, then update the copy and its recorded hash.
- Drop a forked skill from the upstream install with `SHADOWED_SKILLS`, not
  `UpstreamCollection.skip`, and keep its `ref` a literal.
- The work profile is one-way: never add a flag that clears its marker.
- `--plugins` never removes a plugin, and `--status` exits `3` when something
  needs updating.
- Only the dashboard may need `textual`. Scripted paths work without it and say
  so plainly.
- In the dashboard one colour means one thing, and red means failure.

## Where guidance lives

- `AGENTS.md` is the single source for this repository; `CLAUDE.md` only imports
  it.
- `global/AGENTS.md` holds the rules for every project. Install it with
  `./install.sh --global-instructions` (`copy` for agents that do not resolve
  `@path` imports, or without this checkout). `--codex-guidance` also copies its
  `## Continuous improvement` and `## Stay on goal` sections into Codex, so keep
  those headings and keep both sections free of agent-specific settings.
  Keep its `## graphify` section too: the installer checks for it before removing
  the duplicate block graphify adds.
- [`docs/linear-workflow.md`](docs/linear-workflow.md) maps a repository to
  Linear, and [`docs/cloud-skills-sync.md`](docs/cloud-skills-sync.md) covers
  cloud sessions and new repositories.
- When an agent's skill directory changes, update
  [`docs/agent-support.md`](docs/agent-support.md) and the installer mapping
  together.

## Review agents

Before reading the diff, a review agent posts a "review started" comment on the
target (or says it in the session when there is nowhere to comment): who is
reviewing, the exact revision (full head SHA for a PR), and that findings will
follow. Post a new one for each round.
