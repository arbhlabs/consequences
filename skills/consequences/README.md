# Consequences skill

`SKILL.md` is the umbrella skill: the ship gate, points and consequence ladder, the ledger, and how they fit Yap and an Obsidian Brain. It works alone or with the [Consequences](https://github.com/arbhlabs/consequences) repo and the Consequences Brain app.

## Inputs

| Input | Where it comes from | Needed for |
|---|---|---|
| Deliverable path | The exact artifact the owner opens or runs | Ship gate |
| Reference checker and smoke script | Project scripts that inspect the real artifact | Ship gate |
| Checklist | `templates/CHECKLIST.md`, copied into the project | Ship gate |
| Ledger | `Scoreboard.md` or `ledger.jsonl` | Points |
| Runner name | Agent and model, e.g. `Claude Code · Sonnet 5.5` | Points |

## Outputs

- Gate result (`gate: pass N/N`) with the artifact hash, smoke exit code and screenshot path for anything with a screen.
- One points ask line at the end of the final message: `Points for this? Suggested: +N (why)`.
- One append-only ledger row per score change, plus one lesson line when a new mistake or win appears.
- One checklist line for every defect that got through.

## Templates and files

- `templates/gate.sh` — the ship-gate runner (Bash); also installed inside the ship-gate skill.
- `templates/CHECKLIST.md` — the gate checklist to copy into a project.
- `templates/Scoreboard.md` — an Obsidian ledger table.

## Install

The skill installers put this skill in `~/.claude/skills/consequences/` and the ship-gate skill in `~/.claude/skills/ship-gate/`. The Windows `ConsequencesSetup.exe` installs both too.

```bash
# macOS / Linux
curl -fsSL https://raw.githubusercontent.com/arbhlabs/consequences/main/install.sh | bash
```

```powershell
# Windows
irm https://raw.githubusercontent.com/arbhlabs/consequences/main/install.ps1 | iex
```

## Yap integration

Yap's `consequence` pack installs this folder as `~/.agents/skills/consequences/` and `~/.claude/skills/consequences/` (whole folder, templates and this README included). Install the pack alone with `yap install --packs consequence`, or all packs with the default `--packs all`.

To use the Brain or the desktop window as well, install the [Consequences release](https://github.com/arbhlabs/consequences/releases/latest), then point the Brain's config at Yap's Brain folder:

```json
{
  "ledger": "<brain>/Scoreboard.md",
  "notes": "<brain>"
}
```

## Obsidian integration

Copy `templates/Scoreboard.md` to `<vault>/Consequences/Scoreboard.md` (or keep it in the Brain's `Scoreboard.md`). Append one row per score change; never rewrite earlier rows. When the Brain's rules file is present, the skill reads its `Promotion ranks` table live.

## License

MIT. Part of [arbhlabs/consequences](https://github.com/arbhlabs/consequences); the same skill ships in Yap's `consequence` pack.
