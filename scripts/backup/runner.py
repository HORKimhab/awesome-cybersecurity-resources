from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from . import clock
from .archive_org import (
    ArchiveDeferred,
    ArchiveError,
    ArchiveOrgClient,
    apply_backoff,
    backoff_active,
    details_url,
    item_identifier,
)
from .github import GitHubClient
from .packager import DEFAULT_MAX_BYTES, Package, PackageError, artifact_slug, clone_url, package_repo
from .progress import SILENT, Progress
from .sources import Source
from .state import BackupState
from .telegram import TelegramClient, TelegramError, format_repo_post, format_web_post, message_link
from .wayback import WaybackClient, WaybackDeferred, WaybackError

RETRY_LADDER = (3600, 6 * 3600, 24 * 3600, 72 * 3600)
DEFERRED_DELAY = 3600
MAX_ATTEMPTS = 5
MAX_DEFERRALS = 6
DONE = {"success", "skipped"}
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_DEFERRED = 75


@dataclass
class Clients:
    archive: ArchiveOrgClient | None = None
    wayback: WaybackClient | None = None
    telegram: TelegramClient | None = None
    github: GitHubClient | None = None


@dataclass
class Settings:
    password: str
    password_hint: str
    work_dir: Path
    max_repo_bytes: int = DEFAULT_MAX_BYTES
    clone_url_for: Callable[[str], str] = clone_url


@dataclass
class Options:
    limit: int = 20
    only: str | None = None
    url: str | None = None
    dry_run: bool = False
    max_seconds: float | None = None


@dataclass
class Report:
    planned: list[str] = field(default_factory=list)
    processed: int = 0
    progressed: int = 0
    deferred: int = 0
    failed: int = 0
    blocked: bool = False


def exit_code(report: Report) -> int:
    if report.progressed:
        return EXIT_OK
    if report.failed:
        return EXIT_ERROR
    if report.deferred or (report.blocked and not report.processed):
        return EXIT_DEFERRED
    return EXIT_OK


def _due(stage: dict, now: str) -> bool:
    status = stage.get("status", "pending")
    if status == "pending":
        return True
    if status in ("failed", "deferred"):
        if int(stage.get("attempts", 0)) >= MAX_ATTEMPTS:
            return False
        return clock.parse(stage.get("next_attempt_at") or now) <= clock.parse(now)
    return False


class Runner:
    def __init__(
        self,
        state: BackupState,
        state_path: Path,
        sources: Sequence[Source],
        clients: Clients,
        settings: Settings,
        now: Callable[[], str] = clock.now_iso,
        log: Callable[..., None] = print,
        progress: Progress = SILENT,
    ) -> None:
        self.state = state
        self.state_path = state_path
        self.sources = list(sources)
        self.clients = clients
        self.settings = settings
        self.now = now
        self.log = log
        self.progress = progress
        for client in (clients.archive, clients.telegram):
            if client is not None:
                client.progress = progress
        self.ia_available = clients.archive is not None
        self.wayback_available = clients.wayback is not None
        self.assume_all = False

    def _stage_clients(self, kind: str) -> dict[str, bool]:
        if self.assume_all:
            return {name: True for name in (("wayback", "telegram") if kind == "web" else ("archive", "telegram"))}
        if kind == "web":
            return {"wayback": self.wayback_available, "telegram": self.clients.telegram is not None}
        return {"archive": self.ia_available, "telegram": self.clients.telegram is not None}

    def _wayback_settled(self, entry: dict) -> bool:
        wayback = entry.get("wayback", {})
        return (
            wayback.get("status") in DONE
            or self.clients.wayback is None
            or int(wayback.get("attempts", 0)) >= MAX_ATTEMPTS
            or int(wayback.get("deferrals", 0)) >= MAX_DEFERRALS
        )

    def _work_stages(self, entry: dict, now: str) -> list[str]:
        stages = []
        for name, available in self._stage_clients(entry["kind"]).items():
            if available and _due(entry.get(name, {}), now):
                stages.append(name)
        if entry["kind"] == "web" and stages == ["telegram"] and not self.assume_all and not self._wayback_settled(entry):
            return []
        return stages

    def plan(self, options: Options, now: str) -> list[str]:
        order = {s.url: i for i, s in enumerate(self.sources)}
        candidates = []
        for url, entry in self.state.entries.items():
            if not entry.get("in_readme") or url not in order:
                continue
            if options.url and url != options.url:
                continue
            if options.only == "web" and entry["kind"] != "web":
                continue
            if options.only == "repo" and entry["kind"] == "web":
                continue
            stages = self._work_stages(entry, now)
            if not stages:
                continue
            fresh = all(entry.get(s, {}).get("status") == "pending" for s in stages)
            candidates.append((0 if fresh else 1, -clock.parse(entry["queued_at"]).timestamp(), order[url], url))
        candidates.sort()
        return [c[-1] for c in candidates[: options.limit]]

    def run(self, options: Options) -> Report:
        report = Report()
        now = self.now()
        self.state.sync(self.sources, now)
        if self.ia_available and backoff_active(self.state.ia_backoff, now):
            self.log(f"archive.org deferred until {self.state.ia_backoff['until']}")
            self.ia_available = False
            report.blocked = any(
                e.get("in_readme") and "archive" in e and _due(e["archive"], now) for e in self.state.entries.values()
            )
        self.assume_all = options.dry_run
        report.planned = self.plan(options, now)
        if options.dry_run:
            for url in report.planned:
                entry = self.state.entries[url]
                self.log(f"would process {url} [{', '.join(self._work_stages(entry, now))}]")
            return report
        started = time.monotonic()
        for index, url in enumerate(report.planned, 1):
            if options.max_seconds is not None and time.monotonic() - started > options.max_seconds:
                self.log("time budget reached, stopping")
                break
            entry = self.state.entries[url]
            outcomes = self._process(url, entry, f"[{index}/{len(report.planned)}] ")
            self._log_result(entry)
            self.state.save(self.state_path)
            report.processed += 1
            if "success" in outcomes:
                report.progressed += 1
            if "deferred" in outcomes:
                report.deferred += 1
            if "failed" in outcomes:
                report.failed += 1
        self.state.save(self.state_path)
        return report

    def _mark_success(self, stage: dict, **fields) -> str:
        stage.update(status="success", completed_at=self.now(), last_error=None, next_attempt_at=None, **fields)
        return "success"

    def _mark_failure(self, stage: dict, error: Exception | str, deferred: bool = False) -> str:
        if deferred:
            stage["deferrals"] = int(stage.get("deferrals", 0)) + 1
            stage.setdefault("attempts", 0)
            delay = DEFERRED_DELAY
        else:
            stage["attempts"] = int(stage.get("attempts", 0)) + 1
            delay = RETRY_LADDER[min(stage["attempts"], len(RETRY_LADDER)) - 1]
        status = "deferred" if deferred else "failed"
        stage.update(status=status, last_error=str(error)[:500], next_attempt_at=clock.shift(self.now(), delay))
        return status

    def _log_result(self, entry: dict) -> None:
        for name in ("archive", "wayback", "telegram"):
            stage = entry.get(name)
            if not stage:
                continue
            error = stage.get("last_error")
            self.log(f"  {name}: {stage.get('status', 'pending')}" + (f" ({error})" if error else ""))

    def _process(self, url: str, entry: dict, prefix: str = "") -> list[str]:
        now = self.now()
        stages = self._work_stages(entry, now)
        self.log(f"{prefix}processing {url} [{', '.join(stages)}]")
        if entry["kind"] == "web":
            return self._process_web(url, entry, stages)
        return self._process_repo(url, entry, stages)

    def _process_web(self, url: str, entry: dict, stages: list[str]) -> list[str]:
        outcomes = []
        wayback = entry["wayback"]
        if "wayback" in stages:
            try:
                with self.progress.step("Capturing in Wayback"):
                    snapshot = self.clients.wayback.capture(url)
                outcomes.append(self._mark_success(wayback, snapshot_url=snapshot))
            except WaybackDeferred as exc:
                self.wayback_available = False
                outcomes.append(self._mark_failure(wayback, exc, deferred=True))
            except WaybackError as exc:
                outcomes.append(self._mark_failure(wayback, exc))
        if "telegram" in stages and self._wayback_settled(entry):
            telegram = entry["telegram"]
            post = format_web_post(entry["name"], entry["section"], url, wayback.get("snapshot_url") or "")
            try:
                ids = self.clients.telegram.send_text(post)
                outcomes.append(self._telegram_success(telegram, ids))
            except TelegramError as exc:
                outcomes.append(self._mark_failure(telegram, exc))
        return outcomes

    def _telegram_success(self, stage: dict, ids: list[int]) -> str:
        chat = self.clients.telegram.config.chat_id
        links = [link for link in (message_link(chat, i) for i in ids) if link]
        return self._mark_success(stage, message_ids=ids, links=links)

    def _process_repo(self, url: str, entry: dict, stages: list[str]) -> list[str]:
        outcomes = []
        archive = entry["archive"]
        telegram = entry["telegram"]
        slug = artifact_slug(url)
        identifier = item_identifier(slug)
        need_archive = "archive" in stages and self.ia_available
        if need_archive:
            try:
                existing = self.clients.archive.find_existing(identifier)
            except ArchiveError as exc:
                existing = None
                need_archive = False
                outcomes.append(self._mark_failure(archive, exc))
            if existing:
                outcomes.append(self._archive_success(archive, identifier, existing[0], existing[1], None))
                need_archive = False
        need_telegram = "telegram" in stages
        if not (need_archive or need_telegram):
            return outcomes
        package: Package | None = None
        archived_sha = archive.get("sha") if archive.get("status") == "success" else None
        try:
            self._check_remote_size(url)
            package = package_repo(
                self.settings.clone_url_for(url),
                slug,
                self.settings.work_dir,
                self.settings.password,
                self.settings.max_repo_bytes,
                ref=archived_sha,
                progress=self.progress,
            )
        except PackageError as exc:
            if exc.skip:
                for name in ("archive", "telegram"):
                    if entry[name].get("status") not in DONE:
                        entry[name].update(status="skipped", last_error=str(exc))
                if need_telegram:
                    outcomes.append(self._send_repo_link_only(url, entry))
                return outcomes + ["skipped"]
            if need_archive:
                outcomes.append(self._mark_failure(archive, exc))
            if need_telegram:
                outcomes.append(self._mark_failure(telegram, exc))
            return outcomes
        try:
            if package.ref_missing:
                self.log(f"{url}: archived commit {archived_sha} unavailable, sending HEAD {package.sha[:7]}")
            if package.skipped_files:
                self.log(f"{url}: skipped unreadable files {list(package.skipped_files)[:5]}")
            if need_archive:
                outcomes.append(self._upload_archive(url, entry, identifier, package))
            if need_telegram:
                outcomes.append(self._send_repo(url, entry, package))
        finally:
            package.path.unlink(missing_ok=True)
        return outcomes

    def _check_remote_size(self, url: str) -> None:
        if self.clients.github is None:
            return
        size = self.clients.github.repo_size_bytes(url)
        if size is not None and size > self.settings.max_repo_bytes:
            raise PackageError(f"repository is {size} bytes on GitHub, above limit {self.settings.max_repo_bytes}", skip=True)

    def _archive_success(self, stage: dict, identifier: str, filename: str, size: int, sha: str | None) -> str:
        if self.state.ia_backoff:
            self.state.ia_backoff.clear()
        return self._mark_success(stage, identifier=identifier, file=filename, size=size, sha=sha, url=details_url(identifier))

    def _upload_archive(self, url: str, entry: dict, identifier: str, package: Package) -> str:
        metadata = {
            "title": entry["name"] or identifier,
            "source-url": url,
            "section": entry["section"],
            "commit": package.sha,
            "subject": f"cybersecurity;{entry['section']}",
            "description": (
                f"Encrypted snapshot of {url} (commit {package.sha}) from the Awesome Cybersecurity Resources list. "
                "Decrypt with: openssl enc -d -aes-256-cbc -pbkdf2"
            ),
            "password-hint": self.settings.password_hint,
        }
        archive = entry["archive"]
        try:
            result = self.clients.archive.upload(identifier, package.path, metadata, check_existing=False)
        except ArchiveDeferred as exc:
            apply_backoff(self.state.ia_backoff, self.now())
            self.ia_available = False
            return self._mark_failure(archive, exc, deferred=True)
        except ArchiveError as exc:
            return self._mark_failure(archive, exc)
        return self._archive_success(archive, identifier, result.filename, result.size, package.sha)

    def _send_repo(self, url: str, entry: dict, package: Package) -> str:
        archive = entry["archive"]
        archive_url = archive.get("url") if archive.get("status") == "success" else ""
        client = self.clients.telegram
        post = format_repo_post(
            name=entry["name"],
            section=entry["section"],
            source_url=url,
            archive_url=archive_url or "",
            filename=package.filename,
            size=package.size,
            sha=package.sha,
            password_hint=self.settings.password_hint,
            parts=client.part_count(package.path),
        )
        try:
            ids = client.send_archive(package.path, post, f"{entry['name']} {package.filename}")
        except TelegramError as exc:
            return self._mark_failure(entry["telegram"], exc)
        return self._telegram_success(entry["telegram"], ids)

    def _send_repo_link_only(self, url: str, entry: dict) -> str:
        post = format_web_post(entry["name"], entry["section"], url, "")
        try:
            ids = self.clients.telegram.send_text(post)
        except TelegramError as exc:
            return self._mark_failure(entry["telegram"], exc)
        return self._telegram_success(entry["telegram"], ids)
