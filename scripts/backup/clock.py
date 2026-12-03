from __future__ import annotations

from datetime import datetime, timedelta, timezone


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fmt(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_iso() -> str:
    return fmt(datetime.now(timezone.utc))


def shift(value: str, seconds: float) -> str:
    return fmt(parse(value) + timedelta(seconds=seconds))
