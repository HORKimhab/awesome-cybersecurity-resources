from __future__ import annotations

import json
import socket
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

USER_AGENT = "awesome-cybersecurity-resources-backup"


@dataclass
class GitHubClient:
    token: str = ""
    api_base: str = "https://api.github.com"
    timeout: float = 30

    def repo_size_bytes(self, repo_url: str) -> int | None:
        parts = urlsplit(repo_url)
        segments = [s for s in parts.path.split("/") if s]
        if parts.netloc != "github.com" or len(segments) < 2:
            return None
        headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(f"{self.api_base}/repos/{segments[0]}/{segments[1]}", headers=headers)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            exc.close()
            return None
        except (URLError, socket.timeout, TimeoutError, ConnectionError, json.JSONDecodeError):
            return None
        size = payload.get("size") if isinstance(payload, dict) else None
        return int(size) * 1024 if isinstance(size, int) else None
