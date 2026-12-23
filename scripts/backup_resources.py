from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

from backup.config import clients_from_env, load_env_file, settings_from_env
from backup.progress import Progress
from backup.runner import Options, Runner, exit_code
from backup.sources import README_PATH, load_sources
from backup.state import STATE_PATH, BackupState

ROOT = Path(__file__).resolve().parent.parent


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Back up README resources to the Internet Archive and Telegram")
    parser.add_argument("--limit", type=int, default=int(os.environ.get("BACKUP_LIMIT") or 20))
    parser.add_argument("--only", choices=("repo", "web"))
    parser.add_argument("--url", help="process a single source URL (normalized form)")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--no-telegram", action="store_true")
    parser.add_argument("--no-archive", action="store_true", help="disable Internet Archive and Wayback stages")
    parser.add_argument("--max-minutes", type=float, default=None)
    parser.add_argument("--readme", type=Path, default=README_PATH)
    parser.add_argument("--state", type=Path, default=STATE_PATH)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    return parser.parse_args(argv)


def print_stats(state: BackupState) -> None:
    active = [e for e in state.entries.values() if e.get("in_readme")]
    print(f"sources {len(active)} (tracked {len(state.entries)})")
    for kind, count in sorted(Counter(e["kind"] for e in active).items()):
        print(f"kind {kind} {count}")
    for stage in ("archive", "wayback", "telegram"):
        counts = Counter(e[stage]["status"] for e in active if stage in e)
        if counts:
            print(f"{stage} " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    if state.ia_backoff:
        print(f"archive.org backoff level {state.ia_backoff.get('level')} until {state.ia_backoff.get('until')}")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    env = dict(os.environ)
    load_env_file(args.env_file, env)
    clients = clients_from_env(env)
    if args.no_telegram:
        clients.telegram = None
    if args.no_archive:
        clients.archive = clients.wayback = None
    for name, client in (("archive.org", clients.archive), ("wayback", clients.wayback), ("telegram", clients.telegram)):
        if client is None:
            print(f"{name} stage disabled (missing configuration or flag)")
    state = BackupState.load(args.state)
    runner = Runner(
        state, args.state, load_sources(args.readme), clients, settings_from_env(env), progress=Progress()
    )
    options = Options(
        limit=args.limit,
        only=args.only,
        url=args.url,
        dry_run=args.dry_run or args.stats,
        max_seconds=args.max_minutes * 60 if args.max_minutes else None,
    )
    if args.stats:
        runner.log = lambda *_: None
        runner.run(options)
        print_stats(state)
        return 0
    report = runner.run(options)
    print(
        f"planned={len(report.planned)} processed={report.processed} progressed={report.progressed} "
        f"deferred={report.deferred} failed={report.failed} blocked={report.blocked}"
    )
    return exit_code(report)


if __name__ == "__main__":
    sys.exit(main())
