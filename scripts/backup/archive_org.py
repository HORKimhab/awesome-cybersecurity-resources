from __future__ import annotations

import json
import re
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from . import clock
from .progress import SILENT, TrackedReader

BACKOFF_LADDER = (3600, 6 * 3600, 24 * 3600)
USER_AGENT = "awesome-cybersecurity-resources-backup"
ARCHIVE_SUFFIX = ".zip.enc"


class ArchiveError(RuntimeError):
    pass


class ArchiveDeferred(ArchiveError):
    pass


@dataclass
class ArchiveOrgConfig:
    access_key: str
    secret_key: str
    collection: str = ""
    s3_base: str = "https://s3.us.archive.org"
    metadata_base: str = "https://archive.org"
    timeout: float = 1800
    retries: int = 3
    retry_delay: float = 5


@dataclass(frozen=True)
class UploadResult:
    status: str
    identifier: str
    filename: str
    size: int
    url: str


def item_identifier(slug: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", slug.lower()).strip("-.")
    return f"acr-{cleaned}"[:100]


def details_url(identifier: str) -> str:
    return f"https://archive.org/details/{identifier}"


def download_url(identifier: str, filename: str) -> str:
    return f"https://archive.org/download/{identifier}/{quote(filename)}"


def backoff_active(backoff: dict, now: str) -> bool:
    until = backoff.get("until")
    return bool(until) and clock.parse(now) < clock.parse(until)


def apply_backoff(backoff: dict, now: str) -> None:
    level = min(int(backoff.get("level", 0)) + 1, len(BACKOFF_LADDER))
    backoff.update(level=level, until=clock.shift(now, BACKOFF_LADDER[level - 1]))


def _header_value(value: str) -> str:
    flat = " ".join(str(value).split())
    if flat.isascii():
        return flat
    return f"uri({quote(flat, safe='')})"


class ArchiveOrgClient:
    def __init__(self, config: ArchiveOrgConfig) -> None:
        self.config = config
        self.progress = SILENT

    def find_existing(self, identifier: str) -> tuple[str, int] | None:
        request = Request(
            f"{self.config.metadata_base}/metadata/{quote(identifier)}",
            headers={"User-Agent": USER_AGENT},
        )
        try:
            with urlopen(request, timeout=min(self.config.timeout, 60)) as response:
                payload = json.loads(response.read().decode("utf-8") or "{}")
        except HTTPError as exc:
            exc.close()
            if exc.code == 404:
                return None
            raise ArchiveError(f"metadata lookup failed: HTTP {exc.code}") from exc
        except (URLError, socket.timeout, json.JSONDecodeError) as exc:
            raise ArchiveError(f"metadata lookup failed: {exc}") from exc
        for item in payload.get("files") or []:
            name = str(item.get("name", ""))
            if name.endswith(ARCHIVE_SUFFIX):
                return name, int(item.get("size") or 0)
        return None

    def _headers(self, path: Path, metadata: dict, with_collection: bool) -> dict:
        headers = {
            "Authorization": f"LOW {self.config.access_key}:{self.config.secret_key}",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(path.stat().st_size),
            "User-Agent": USER_AGENT,
            "x-archive-auto-make-bucket": "1",
            "x-archive-meta-mediatype": "data",
        }
        for key, value in metadata.items():
            if value not in (None, ""):
                headers[f"x-archive-meta-{key}"] = _header_value(value)
        if with_collection and self.config.collection:
            headers["x-archive-meta-collection"] = self.config.collection
        return headers

    def _put(self, identifier: str, path: Path, metadata: dict, with_collection: bool) -> None:
        url = f"{self.config.s3_base}/{quote(identifier)}/{quote(path.name)}"
        size = path.stat().st_size
        with path.open("rb") as handle, self.progress.step("Uploading to archive.org", size) as step:
            body = TrackedReader(handle, step, "waiting for server")
            request = Request(url, data=body, method="PUT", headers=self._headers(path, metadata, with_collection))
            with urlopen(request, timeout=self.config.timeout) as response:
                response.read()

    def _result(self, status: str, identifier: str, filename: str, size: int) -> UploadResult:
        return UploadResult(status, identifier, filename, size, details_url(identifier))

    def upload(self, identifier: str, path: Path, metadata: dict, check_existing: bool = True) -> UploadResult:
        if check_existing:
            existing = self.find_existing(identifier)
            if existing:
                return self._result("exists", identifier, *existing)
        size = path.stat().st_size
        with_collection = True
        dropped_collection = False
        attempt = 0
        while True:
            attempt += 1
            try:
                self._put(identifier, path, metadata, with_collection)
                return self._result("uploaded", identifier, path.name, size)
            except HTTPError as exc:
                body = exc.read()[:200].decode("utf-8", "replace")
                exc.close()
                if exc.code == 503:
                    raise ArchiveDeferred("archive.org returned 503 Slow Down") from exc
                if exc.code == 403 and with_collection and not dropped_collection:
                    with_collection, dropped_collection = False, True
                    attempt -= 1
                    continue
                error = f"HTTP {exc.code}: {body}"
                retryable = exc.code >= 500 or exc.code == 429
            except (URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
                error, retryable = str(exc), True
            existing = self.find_existing(identifier)
            if existing and existing == (path.name, size):
                return self._result("uploaded", identifier, path.name, size)
            if not retryable or attempt >= self.config.retries:
                raise ArchiveError(f"upload failed after {attempt} attempt(s): {error}")
            time.sleep(self.config.retry_delay * attempt)
