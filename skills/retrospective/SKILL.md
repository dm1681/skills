---
name: retrospective
metadata:
  version: "1.0.0"
description: "Use when reviewing completed work, investigating repeat mistakes or user corrections, or capturing a lesson that could improve future development."
---

# Retrospective

Choose the smallest review that answers the question. Follow the current
task's permissions and the project's rules. A review request alone calls
for findings and recommendations. In an implementation task, make a
small preventive change when it belongs to that task.

## Choose the depth

- **Quick.** Before finishing substantial work, use the evidence already
  in the session. What took a second try? What caught an error early?
  Would a future contributor make a different decision with that knowledge?
  If nothing would change, finish silently. Otherwise keep the most useful
  lesson in the existing work or handoff.
- **Focused.** After a recurring failure or meaningful correction, trace
  one example to the earliest wrong assumption. Check whether the same
  conditions still apply. Identify the smallest check or change that
  would have prevented it. A question about a choice is not a correction.
- **Deep.** For a requested retrospective, state the period or revision
  range. Compare changes, reviews, test results and issue handoffs in
  scope. Look for patterns across independent examples, including what
  worked. Check whether later work already solved each problem. Rank the
  remaining opportunities by impact, recurrence and cost. Cite the evidence
  and flag gaps. Use private sessions only when the user authorized them.

## Put the lesson where it will help

| Evidence | Best home |
| --- | --- |
| A reproducible defect | A regression test next to the affected behavior. Run it before and after the fix when possible. |
| A repeated manual step or a missed prerequisite | An existing command, validation check or diagnostic. Verify the failure message and the successful path. |
| Setup friction or a design tradeoff | The relevant setup guide, troubleshooting section or decision record. |
| A project rule that needs judgment | The nearest project instructions. Give one concrete example if it removes ambiguity. |
| A measured result or a remaining blocker | The project's existing evidence report or issue handoff. Preserve negative results and limits. |
| A reusable method across projects | The appropriate shared skill. A personal default belongs in user guidance only when the user wants it applied across projects. |

For example, a test polluted by a local Git hook suggests isolating the
test repository. Disabling hooks on the developer's machine would also
affect unrelated projects. A simulated playback test supports a claim
about the simulation. It leaves physical playback unverified.

## Close the loop

- Check for existing coverage. Improve one source of truth and link to it.
  If a test or tool fully captures the lesson, skip the extra prose.
- Keep private examples, paths, transcripts and identifiers out of shared
  guidance. Generalize only when the evidence supports it. A one-off
  preference stays local unless the user makes it a standing choice.
- Verify any change through the path a future contributor will use.
  Distinguish what you changed, what you verified and what remains a
  recommendation. If the fix is outside scope, describe it briefly.
- Use an existing review or handoff when one is appropriate. Avoid a
  second report, new mandatory gate, or extra task for routine work.
  Do not start another retrospective on the retrospective itself.
