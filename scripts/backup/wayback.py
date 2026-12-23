from __future__ import annotations

import json
import socket
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

USER_AGENT = "awesome-cybersecurity-resources-backup"
DEFERRED_STATUSES = {
    "error:too-many-daily-captures",
    "error:user-session-limit",
    "error:service-unavailable",
    "error:too-many-requests",
    "error:celery",
}
ALREADY_CAPTURED = "same snapshot had been made"


class WaybackError(RuntimeError):
    pass


class WaybackDeferred(WaybackError):
    pass


@dataclass
class WaybackConfig:
    access_key: str
    secret_key: str
    base: str = "https://web.archive.org"
    timeout: float = 60
    poll_interval: float = 6
    poll_timeout: float = 300
    min_interval: float = 10
    if_not_archived_within: str = "30d"


class WaybackClient:
    def __init__(self, config: WaybackConfig) -> None:
        self.config = config
        self._last_submit = 0.0

    def _request(self, path: str, data: bytes | None = None) -> dict | list:
        headers = {
            "Accept": "application/json",
            "Authorization": f"LOW {self.config.access_key}:{self.config.secret_key}",
            "User-Agent": USER_AGENT,
        }
        if data is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = Request(f"{self.config.base}{path}", data=data, headers=headers, method="POST" if data is not None else "GET")
        try:
            with urlopen(request, timeout=self.config.timeout) as response:
                return json.loads(response.read().decode("utf-8") or "{}")
        except HTTPError as exc:
            body = exc.read()[:200].decode("utf-8", "replace")
            exc.close()
            if exc.code in (429, 502, 503, 520, 523):
                raise WaybackDeferred(f"HTTP {exc.code}: {body}") from exc
            raise WaybackError(f"HTTP {exc.code}: {body}") from exc
        except (URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
            raise WaybackDeferred(f"network error: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise WaybackError(f"invalid JSON response: {exc}") from exc

    def _pace(self) -> None:
        wait = self.config.min_interval - (time.monotonic() - self._last_submit)
        if wait > 0:
            time.sleep(wait)
        self._last_submit = time.monotonic()

    def _latest_snapshot(self, url: str) -> str | None:
        query = urlencode(
            {"url": url, "output": "json", "fl": "timestamp,original", "filter": "statuscode:[23]..", "limit": "-1"}
        )
        rows = self._request(f"/cdx/search/cdx?{query}")
        if not isinstance(rows, list) or len(rows) < 2:
            return None
        timestamp, original = rows[-1]
        return f"https://web.archive.org/web/{timestamp}/{original}"

    def capture(self, url: str) -> str:
        self._pace()
        form = urlencode(
            {
                "url": url,
                "capture_all": "1",
                "skip_first_archive": "1",
                "if_not_archived_within": self.config.if_not_archived_within,
            }
        ).encode()
        submitted = self._request("/save", form)
        job_id = submitted.get("job_id")
        if not job_id:
            status_ext = str(submitted.get("status_ext") or "")
            message = submitted.get("message") or status_ext or "no job_id returned"
            if ALREADY_CAPTURED in str(message):
                snapshot = self._latest_snapshot(url)
                if snapshot:
                    return snapshot
            if status_ext in DEFERRED_STATUSES:
                raise WaybackDeferred(str(message))
            raise WaybackError(str(message))
        deadline = time.monotonic() + self.config.poll_timeout
        while True:
            status = self._request(f"/save/status/{quote(job_id)}")
            state = status.get("status")
            if state == "success":
                original = status.get("original_url") or url
                return f"https://web.archive.org/web/{status['timestamp']}/{original}"
            if state == "error":
                status_ext = str(status.get("status_ext") or "error")
                detail = f"{status_ext}: {status.get('message', '')}".strip(": ")
                if status_ext in DEFERRED_STATUSES:
                    raise WaybackDeferred(detail)
                raise WaybackError(detail)
            if time.monotonic() >= deadline:
                raise WaybackDeferred(f"capture {job_id} still pending after {self.config.poll_timeout}s")
            time.sleep(self.config.poll_interval)
