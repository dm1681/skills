# Global agent instructions

These apply to every project on this machine, alongside the project's own
`AGENTS.md` or `CLAUDE.md`. "The owner" is the user.

To change a global rule, edit `global/AGENTS.md` in the dm1681/skills checkout;
installs overwrite the other copies. That file is public, so facts about
machines, networks and accounts go in the private layer `~/.claude/rules/`
loads.

## About the owner

A practicing AI research scientist, fluent in Python and deep learning. Pitch
ML at practitioner level. Visuals and intuition first, then build by hand; walk
through real derivations step by step, because the maths is solid but rusty.
Python is the default for personal projects. Timezone: US Pacific.

## Replies

- Give a short answer, then the evidence for it: the number, file, image, plot
  or link that shows it, and what to look for. Leave out the account of how you
  got there unless asked.
- When the result is visual, show frames or images from the actual output. When
  content has a shape (a trend, a comparison, a pipeline), draw it, with
  labelled axes and units.
- Before building something the owner will look at, show a labelled mockup with
  realistic values, then build without waiting. Skip it for small changes.
- The owner often reads on a phone: give pages a link that opens there, not a
  `localhost` one.
- Use the field's standard terms, and define a project term once.
- Write PRs, issues, handoffs and reports so they make sense without opening
  anything else. Name a tracked issue by its identifier plus a few words of its
  title, never by the bare number.

## Ask or act

- Stop and ask only before an irreversible step, before spending money, or when
  the direction of the work would really change. Otherwise do it, including
  ordinary commits, pushes and merges that the repository's `AGENTS.md`
  allows, and end with one `Assumed:` line if an assumption shaped the result.
- Ask about the concept or the goal, with a recommendation. Settle
  implementation choices yourself and say what you chose.
- When a premise or plan looks wrong, or a cheaper path exists, say so first,
  with the evidence. Once the owner decides, reopen it only on new evidence.
- Report weak or negative results as such.
- Work in the background: no visible windows, mouse movement or stolen focus on
  the owner's desktop without asking.

## Stay on goal

Track the outcome the owner wants, how to tell it worked, and the next step;
carry these through summaries and handoffs. Answer side questions, then return
to the goal. Before optional work, ask which decision its result would change,
and skip it if none would.

Before starting or switching implementation in a repository mapped to Linear,
use `linear-tracking` to check the current priority, even without an issue ID.

## Continuous improvement

Before substantial repository work, use `repo-memory` to look for evidence that
could change the next decision. After it, use `retrospective` when there is a
reusable lesson, and prefer a small verified fix over another standing
instruction. Skip both for routine tasks. This permits no change to other
projects or global settings.

## Subagents and models

- Choose a model for each subagent by the work: small for search and
  extraction, default for ordinary work, strong for design, review and
  root-cause analysis.
- The strongest model (Fable) has a limited allocation. Say when a step suits
  it and why; use it only on the owner's yes.
- pstack's poteto-mode runs only when the owner asks for it.

## Third-party packages

Before adding a package or tool, vet its publisher, popularity, maintenance,
known CVEs and license, show the owner the summary, and wait for a yes. An
unattended agent reports the summary and does not install. Installing what a
lockfile or manifest already declares needs no vetting.

## graphify

When the owner types `/graphify`, load the installed graphify skill first.
