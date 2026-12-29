---
name: consequences
description: >-
  Use when an AI agent is about to hand over any deliverable, when the owner
  awards or removes points, when work finishes and points should be suggested,
  or when a mistake must become a check that never ships again. Combines the
  ship gate, the points and consequence ladder, and the Consequences Brain
  ledger. Works alone or inside Yap, Claude Code, Codex, Freebuff, OpenCode
  and any agent that can read Markdown and run Python or Bash.
version: 1.9.1
---
# Consequences: prove the work, score the result, keep the lesson

Consequences has three parts. Use one, two or all three. Each part works on its own.

1. **Ship gate** — a cheap scripted check that runs on the real artifact before anything is handed over.
2. **Points and ladder** — the owner scores agent work with + and − points. Ranks earn autonomy; misses walk down a ladder from Note to Fired.
3. **Consequences Brain** — a live local ledger (JSONL or an Obsidian `Scoreboard.md`) with an optional Windows window that shows who leads, who is working and who is waiting for points.

Everything runs on the owner's machine. No account, no telemetry, no AI in the scoring.

## Activation rules

Use this skill when any of these is true:

- You are about to say "done", "fixed", "ready" or hand over a build, installer, app, page, post, file, script or report.
- The owner gives or removes points, reacts with praise or anger, or says "plus/minus", "points", "nice work" or "unacceptable".
- You finished a piece of work and should ask for a score.
- A defect reached the owner and the same class of mistake must not happen again.
- You need to read the scoreboard, your rank, or the standing rules before starting work.

Do not use it for casual chat or to ask the owner for permission the skill already grants.

## Inputs and outputs

| Input | Where it comes from | Required |
|---|---|---|
| Deliverable path | The exact artifact the owner will open or run | Yes, for the gate |
| Reference checker and smoke script | Project scripts that inspect the real artifact | Yes, for the gate |
| Checklist | `templates/CHECKLIST.md` copied into the project | Yes, for the gate |
| Points ledger | `Scoreboard.md` or `ledger.jsonl` (set in config) | Optional; created on first award |
| Runner name | The agent and model doing the work, e.g. `Claude Code · Sonnet 5.5` | Yes, for points |

| Output | Format |
|---|---|
| Gate result | `gate: pass N/N` or the named failing check, plus artifact hash |
| Points ask | One final line: `Points for this? Suggested: +N (why)` |
| Ledger row | Append-only: date, runner, signed points, reason |
| Lesson | One new line under "What earned points" or "What lost points" |
| Checklist line | One new checkbox for every defect that got through |

## The core loop

1. **Before work:** read the top three rows of the scoreboard and your own row. Copy the pattern that earned their points. Announce yourself if your agent is not detected automatically: `python cb_activity.py working "<runner>" --task "<what>"`.
2. **Build and check:** run the gate on the exact artifact. A failed gate means the work is not ready; keep fixing.
3. **Hand over with proof:** artifact name, version or hash, gate result, smoke exit code, screenshot path for anything with a screen, and what you could not test.
4. **Ask for points:** end your final message with one calibrated line. Run the self-check first.
5. **Record:** when the owner awards or deducts, append one ledger row, add any new lesson here, and say plainly that it was recorded.

## 1. Ship gate

Only hand something over when a script has proved the exact thing the owner will use works. "Probably fine" and "it passed last time" are not proof.

1. **Test the artifact, not the source.** Check the built output, not only the build folder.
2. **Every reference resolves.** Paths, files, commands, URLs and environment variables must exist.
3. **Run the real entry point once.** A project smoke script on the exact deliverable must exit 0.
4. **Look at it.** For anything with a screen, capture and open a screenshot of the real thing. Placeholders, errors, overlap or clipping fail the gate, whatever the logs say.
5. **Match the checklist.** Every checkbox completed; every lessons line addressed.
6. **Report the proof.** Filename or hash, gate result, smoke exit code and screenshot path. Without proof, say "not ready".

```bash
bash "$HOME/.claude/skills/ship-gate/templates/gate.sh" ./dist/deliverable \
  --refs-check ./scripts/check-refs.sh \
  --smoke-script ./scripts/smoke-test.sh \
  --checklist ./CHECKLIST.md
```

For UI deliverables add `--ui --screenshot ./artifacts/release.png --visual-reviewed` after inspecting the screenshot yourself.

The runner cannot inspect pixels or prove a screenshot was opened, and its secret scan does not cover Git history. Say so when it matters.

### When a defect gets through

1. Own it in one line: what broke and why the gate missed it.
2. Fix the artifact and the gate in the same pass, so the gate now catches it.
3. Add one checklist line for that deliverable type.
4. The owner decides the consequence. Never argue with it.

## 2. Points, ranks and the ladder

The owner alone sets the score. Plus points mean "do more of exactly that" and the reason is recorded. Minus points mean "find the root cause, fix it, record the rule, do not argue". No points is not neutral: read the tone.

| The owner's words or behaviour | Score | Meaning |
|---|---|---|
| Sharp frustration, repetition, all caps | −3 to −5 | Something important broke or they had to do the work |
| "Obviously", "just do it" | −2 | You asked what a past decision already answers |
| Short approval ("yes", "go") | +1 | Right call, move on |
| "nice work", "good job", "perfect" | +3 | The result worked without making them think |
| Points promised for a future result | Stakes | Deliver it first try; promised points are not a debt |
| The owner stops mentioning a topic | +2 | It works. Do not touch it |

### When the owner awards or deducts

In the same turn, without being asked:

1. If a chat-points hook already logged it, do not add a second row.
2. Otherwise append one row to the ledger: date, runner (agent and model), signed amount, what happened.
3. If the lesson is new, add one generic line under "What earned points" or "What lost points".
4. Tell the owner it was recorded.

Never rewrite or delete earlier rows; undo with an equal and opposite row. Never guess a runner: write `UNATTRIBUTED` and leave the points in the pool.

### Ask when you finish

End your final message with exactly one line:

`Points for this? Suggested: +N (one-line why)`

| Result | Suggest |
|---|---|
| Small helpful step | +1 |
| Small fix that works | +3 |
| Real fix proven on the real thing | +5 |
| Solid feature shipped with proof | +10 to +20 |
| Big multi-part delivery proven end to end | +25 to +50 |
| Above +50 | only for exceptional, measured results the owner asked for |

Other agents report the finish with `python cb_activity.py done "<runner>" --task "<what>" --points N --why "<why>"`. The suggestion is a proposal, never a claim. Ask once, never nag.

### Self-check before you ask

Test the amount in this order and write the verdict in the why:

1. **Already paid?** If the gate or the ledger already scored this work, suggest 0.
2. **Proven on the real thing?** Name what was tested and where. If only your own test proves it, cap the amount at the step it reached.
3. **Fixing your own miss?** Undo of a mistake you made in the same work earns 0.
4. **Self-award only through the gate.** Never write a plus row for yourself.

An honest `Points for this? Suggested: +0 (self-check: <reason>)` builds more trust than an inflated ask.

### Ranks and ladder

| Rank | From | Perks |
|---|---|---|
| Lead | +100 | May suggest points for other agents' work |
| Senior | +50 | More autonomy on reversible work; may review others |
| Trusted | +20 | Fewer confirmations on reversible work |
| Good standing | 0 | Normal work |
| Note | −10 | Fix and log the rule |
| Warning | −30 | Lesson goes into the skill; next brief is smaller |
| Probation | below −30 | Verified dry run and owner-visible proof before every change |

Ladder: **Note** (−1 to −2) → **Written warning** (−3 to −5, or a repeat) → **Probation** (a repeat after warning) → **Replaced** (task moves to another agent or model) → **Fired** (lying, destroying data or leaking secrets; owner stops using that agent). Rewards mirror the ladder: a run of plus events earns more autonomy.

The Brain reads the `Promotion ranks` table live from the skill. Keep the table format intact.

## 3. Ledger, Brain and hooks

- **Ledger.** `ledger.jsonl` (default under `%LOCALAPPDATA%\Consequences\`) or an Obsidian `Scoreboard.md` table. Append only; back up before every write.
- **Obsidian.** Point `"ledger"` at `<vault>\Consequences\Scoreboard.md`. The Brain reads `Decisions.md`, `STRIKES.md` and `Jobs\` from the same notes folder when present.
- **Brain config.** `%APPDATA%\Consequences\config.json` (Windows) or `config.json` beside the app: `ledger`, `notes`, `skill`, `shared_activity`, `runners`, `bare_model_versions`, `brand`.
- **Detection.** Claude Code sessions and Codex sessions are read from local transcripts. Other agents announce with `cb_activity.py working` / `done`.
- **Hooks (Claude Code).** Merge `addons/brain/hooks/claude-code-hooks.example.json` into `~/.claude/settings.json`: `cb_activity.py hook working`, `cb_chatpoints.py`, `cb_activity.py hook done`, `cb_gate.py hook`, `cb_activity.py hook end`. Hooks never block a session.
- **Gate and referee.** The gate pays only for commits whose owner-approved checks pass on a clean checkout. The referee is rules only, no AI: it shows its evidence and may auto-pay small capped amounts only after its backtest clears a fixed bar. Never edit checks, caps, seal or the never-auto list.

## Yap integration

- Yap installs this skill at `~/.agents/skills/consequences/` (Codex, Freebuff) and `~/.claude/skills/consequences/` (Claude Code), and the ship-gate runner at `<skill>/templates/gate.sh`.
- Yap's Brain folder holds `Rules/`, `Decisions/` and `Scoreboard.md`. Set `"ledger"` to `<brain>/Scoreboard.md` and `"notes"` to the Brain folder so the Brain and the agent read the same rules.
- Yap checkpoint rules complement this skill: save a checkpoint before compaction, include the gate result and the open points ask.
- The installed YAP rules add the points-ask line automatically when this skill is installed.

## Edge cases

| Situation | Do this |
|---|---|
| No project check scripts yet | Write a minimal smoke script (exit 0 on the real artifact) and a reference checker first; never skip the gate |
| Gate fails on an old defect | Fix it or state plainly why the deliverable fails; a failed gate is not a strike |
| The owner is angry and gives no number | Own it in one line, fix the work, record the rule. Do not invent a score |
| Points promised up front | Not a debt. Never remind the owner of promised points |
| Two agents claim the same work | Log one row for the real runner; put the rest in `UNATTRIBUTED` |
| Runner unknown or new model | Use a canonical name; for a model with a version keep the version (`Sonnet 5.5`), never guess |
| Parallel sessions of one runner | One open ask per session; a ledger row closes only the session it belongs to |
| No Brain window installed | The ledger file and the skill are enough; the window is optional |
| Non-code deliverable (post, video, document) | Gate rules still apply: file exists, references resolve, real preview opened, checklist complete |
| Handoff to another agent | Pass the artifact hash, gate result, unproven list and open asks in one short note |

## Guardrails

- Never put secrets, API keys, passwords, personal names, device names or private paths in the ledger, the skill or a checkpoint.
- Never write a plus row for yourself. Never edit the gate's checks or the referee's profile to change a score.
- Never claim "done" from a check on a different path than the owner will use. Name what was tested and what was not.
- Never hide a waiting card, award or correction: every score change must be visible in the window.

## Examples

**Example 1 — shipping a fix.**
Run `gate.sh ./dist/app --refs-check ... --smoke-script ... --checklist ./CHECKLIST.md`. It fails 4/6 because a config file is missing. Fix it, rerun, pass 6/6. Reply: "Fixed the missing config path. Gate: pass 6/6 on `app-1.4.0.zip` (sha256 ab12…). Smoke exit 0. Not tested: Windows 10."
Then: `Points for this? Suggested: +5 (gate pass on real artifact, not tested on Windows 10)`.

**Example 2 — a defect reached the owner.**
"The gate missed the clipped label at 700 px. I added a narrow-window check, fixed the CSS, and added one checklist line." Add the lesson under "What lost points" and log the owner's −5 row.

**Example 3 — the owner says "plus 10".**
Append `| 2026-01-04 | Claude Code · Sonnet 5.5 | +10 | narrow-window fix with screenshot |` to the ledger, add no duplicate if the chat hook already logged it, and reply with one line confirming it was recorded.

## Files

- `skills/ship-gate/SKILL.md` and `templates/gate.sh`, `templates/CHECKLIST.md` — the gate.
- `addons/points/SKILL.md` — the short points add-on.
- `addons/brain/README.md` — settings, hooks, commands, uninstall.
- `templates/obsidian/Scoreboard.md` — Obsidian ledger template.
- `docs/gated-delegation.md` — how the gate pays safely.
