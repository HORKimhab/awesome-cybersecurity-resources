# Awesome Cybersecurity Resources

Curated list; `README.md` (~8k lines, ~440 KB) is the only catalog.

- **Never read README.md whole.** Use `python3 scripts/curate.py prep|add|find` (see `--help`).
- Add/remove/move resources: `/add url1 url2` or the `resource-curator` agent. Rules: `.claude/skills/cybersecurity-resource-curator/SKILL.md` (mirror changes to `.agents/skills/...`).
- Never edit `data/automation/state.json` or `data/backup/state.json`; their scripts and workflows own them.
- Backups (Internet Archive, Telegram): `doc/backup.md`.
- Code and config files carry no comments or docstrings; explanations go in `doc/`.
- Commit only when asked, on a `<type>/<short-description>` branch, never directly on `main`.
- Commit messages follow Conventional Commits: `<type>(<optional scope>): <subject>`.
  - Types: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `build`, `ci`, `chore`, `revert`.
  - Subject: imperative, lowercase start, no trailing period, at most 72 characters. One logical change per commit.
  - Breaking changes: `!` after the type/scope plus a `BREAKING CHANGE:` footer.
  - Resource additions keep `docs: add Name1, Name2 (url1, url2)` and may exceed 72 characters.
  - Other examples: `fix(backup): ...`, `chore(skill): ...`, `chore(agent): ...`.
