# Awesome Cybersecurity Resources

Curated list; `README.md` (~8k lines, ~440 KB) is the only catalog.

- **Never read README.md whole.** Use `python3 scripts/curate.py prep|add|find` (see `--help`).
- Add/remove/move resources: `/add url1 url2` or the `resource-curator` agent. Rules: `.claude/skills/cybersecurity-resource-curator/SKILL.md` (mirror changes to `.agents/skills/...`).
- Never edit `data/automation/state.json` or `data/backup/state.json`; their scripts and workflows own them.
- Backups (Internet Archive, Telegram): `doc/backup.md`.
- Code and config files carry no comments or docstrings; explanations go in `doc/`.
- Commit only when asked. Style: `docs: add Name1, Name2 (url1, url2)`, `chore(skill|agent): ...`.
