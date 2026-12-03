from __future__ import annotations

import tempfile
from pathlib import Path
from typing import MutableMapping

from .archive_org import ArchiveOrgClient, ArchiveOrgConfig
from .github import GitHubClient
from .packager import DEFAULT_MAX_BYTES
from .runner import Clients, Settings
from .telegram import TelegramClient, TelegramConfig
from .wayback import WaybackClient, WaybackConfig

DEFAULT_PASSWORD = "awesome-cybersecurity-resources"
DEFAULT_PASSWORD_HINT = "Public password, see the Backups section of acr-readme.md"


def load_env_file(path: Path, env: MutableMapping[str, str]) -> None:
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.removeprefix("export ").strip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key or " " in key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        env.setdefault(key, value)


def _int(env, key: str, default: int) -> int:
    value = env.get(key, "").strip()
    return int(value) if value else default


def clients_from_env(env) -> Clients:
    access, secret = env.get("ARCHIVE_ORG_ACCESS_KEY", ""), env.get("ARCHIVE_ORG_SECRET_KEY", "")
    archive = wayback = telegram = None
    if access and secret:
        archive = ArchiveOrgClient(
            ArchiveOrgConfig(
                access_key=access,
                secret_key=secret,
                collection=env.get("ARCHIVE_ORG_COLLECTION", ""),
                timeout=_int(env, "ARCHIVE_ORG_UPLOAD_TIMEOUT_SECONDS", 1800),
                retries=_int(env, "ARCHIVE_ORG_UPLOAD_RETRIES", 3),
            )
        )
        wayback = WaybackClient(WaybackConfig(access_key=access, secret_key=secret))
    token, chat = env.get("TELEGRAM_BOT_TOKEN", ""), env.get("TELEGRAM_CHAT_ID", "")
    if token and chat:
        telegram = TelegramClient(
            TelegramConfig(
                bot_token=token,
                chat_id=chat,
                timeout=_int(env, "TELEGRAM_UPLOAD_TIMEOUT_SECONDS", 600),
                retries=_int(env, "TELEGRAM_UPLOAD_RETRIES", 3),
                max_upload_bytes=_int(env, "TELEGRAM_MAX_UPLOAD_BYTES", 49_000_000),
            )
        )
    github = GitHubClient(token=env.get("GITHUB_TOKEN", "") or env.get("GH_TOKEN", ""))
    return Clients(archive=archive, wayback=wayback, telegram=telegram, github=github)


def settings_from_env(env) -> Settings:
    work_dir = env.get("BACKUP_WORK_DIR", "")
    return Settings(
        password=env.get("BACKUP_ARCHIVE_PASSWORD", "") or DEFAULT_PASSWORD,
        password_hint=env.get("BACKUP_PASSWORD_HINT", "") or DEFAULT_PASSWORD_HINT,
        work_dir=Path(work_dir) if work_dir else Path(tempfile.gettempdir()) / "acr-backup",
        max_repo_bytes=_int(env, "BACKUP_MAX_REPO_BYTES", DEFAULT_MAX_BYTES),
    )
