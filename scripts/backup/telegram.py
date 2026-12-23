from __future__ import annotations

import http.client
import json
import socket
import tempfile
import time
import uuid
from dataclasses import dataclass
from html import escape
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from .progress import SILENT, TrackedReader

MAX_MESSAGE = 4096
MAX_CAPTION = 1024
CHUNK = 1024 * 1024


class TelegramError(RuntimeError):
    def __init__(self, status: int, description: str, retry_after: int = 0) -> None:
        super().__init__(f"HTTP {status}: {description}")
        self.status = status
        self.retry_after = retry_after

    @property
    def retryable(self) -> bool:
        return self.status == 429 or self.status >= 500 or self.status == 0


@dataclass
class TelegramConfig:
    bot_token: str
    chat_id: str
    base: str = "https://api.telegram.org"
    timeout: float = 600
    retries: int = 3
    retry_delay: float = 5
    max_upload_bytes: int = 49_000_000
    min_interval: float = 3


def message_link(chat_id: str, message_id: int) -> str | None:
    chat = str(chat_id)
    if chat.startswith("@"):
        return f"https://t.me/{chat[1:]}/{message_id}"
    if chat.startswith("-100"):
        return f"https://t.me/c/{chat[4:]}/{message_id}"
    return None


def _human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def format_repo_post(
    name: str,
    section: str,
    source_url: str,
    archive_url: str,
    filename: str,
    size: int,
    sha: str,
    password_hint: str,
    parts: int,
) -> str:
    lines = [
        f"<b>{escape(name)}</b>",
        f"Section: {escape(section)}",
        f"Source: {escape(source_url)}",
    ]
    if archive_url:
        lines.append(f"Internet Archive: {escape(archive_url)}")
    lines += [
        f"File: <code>{escape(filename)}</code> ({_human_size(size)})",
        f"Commit: <code>{escape(sha[:12])}</code>",
        f"Password: {escape(password_hint)}",
        f"Decrypt: <code>openssl enc -d -aes-256-cbc -pbkdf2 -in {escape(filename)} -out {escape(filename.removesuffix('.enc'))}</code>",
    ]
    if parts > 1:
        lines.append(f"Sent in {parts} parts. Join: <code>cat {escape(filename)}.part-* &gt; {escape(filename)}</code>")
    lines.append(f"#{escape(section.replace(' ', '_').replace('&', 'and'))}")
    return "\n".join(lines)


def format_web_post(name: str, section: str, url: str, snapshot_url: str) -> str:
    lines = [f"<b>{escape(name)}</b>", f"Section: {escape(section)}", f"Link: {escape(url)}"]
    if snapshot_url:
        lines.append(f"Wayback: {escape(snapshot_url)}")
    lines.append(f"#{escape(section.replace(' ', '_').replace('&', 'and'))}")
    return "\n".join(lines)


def _safe_cut(text: str, limit: int) -> int:
    cut = limit
    open_tag = text.rfind("<", 0, cut)
    if open_tag > text.rfind(">", 0, cut):
        cut = open_tag
    amp = text.rfind("&", 0, cut)
    if amp != -1 and text.find(";", amp, cut) == -1 and cut - amp <= 10:
        cut = amp
    return cut or limit


def split_html(text: str, limit: int = MAX_MESSAGE) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            cut = _safe_cut(line, limit)
            chunks.append(line[:cut])
            line = line[cut:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current or not chunks:
        chunks.append(current)
    return chunks


def plain_caption(text: str, limit: int = MAX_CAPTION) -> str:
    escaped = escape(text, quote=False)
    if len(escaped) <= limit:
        return escaped
    return escaped[: _safe_cut(escaped, limit)]


def _decode(status: int, body: bytes) -> dict:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise TelegramError(status, body[:200].decode("utf-8", "replace"))
    if status >= 400 or not isinstance(payload, dict) or payload.get("ok") is not True:
        description = str(payload.get("description") if isinstance(payload, dict) else payload)
        parameters = payload.get("parameters") if isinstance(payload, dict) else None
        retry_after = int((parameters or {}).get("retry_after") or 0)
        raise TelegramError(status if status >= 400 else 500, description, retry_after)
    result = payload.get("result")
    return result if isinstance(result, dict) else {}


def _split(path: Path, output_dir: Path, max_bytes: int) -> list[Path]:
    count = max(1, -(-path.stat().st_size // max_bytes))
    width = max(3, len(str(count)))
    parts = []
    with path.open("rb") as source:
        for index in range(1, count + 1):
            part = output_dir / f"{path.name}.part-{index:0{width}d}-of-{count:0{width}d}"
            with part.open("wb") as handle:
                remaining = max_bytes
                while remaining and (chunk := source.read(min(CHUNK, remaining))):
                    handle.write(chunk)
                    remaining -= len(chunk)
            parts.append(part)
    return parts


class TelegramClient:
    def __init__(self, config: TelegramConfig) -> None:
        self.config = config
        self._last_send = 0.0
        self.progress = SILENT

    def _connection(self) -> http.client.HTTPConnection:
        parts = urlsplit(self.config.base)
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        return cls(parts.netloc, timeout=self.config.timeout)

    def _path(self, method: str) -> str:
        prefix = urlsplit(self.config.base).path.rstrip("/")
        return f"{prefix}/bot{self.config.bot_token}/{method}"

    def _pace(self) -> None:
        wait = self.config.min_interval - (time.monotonic() - self._last_send)
        if wait > 0:
            time.sleep(wait)
        self._last_send = time.monotonic()

    def _with_retries(self, operation) -> dict:
        attempt = 0
        while True:
            attempt += 1
            self._pace()
            try:
                return operation()
            except (OSError, socket.timeout, http.client.HTTPException) as exc:
                error = TelegramError(0, f"network error: {exc}")
            except TelegramError as exc:
                error = exc
            if not error.retryable or attempt >= self.config.retries:
                raise error
            time.sleep(error.retry_after or min(self.config.retry_delay * attempt, 30))

    def _post_form(self, method: str, fields: dict) -> dict:
        body = urlencode(fields).encode()
        connection = self._connection()
        try:
            connection.request("POST", self._path(method), body=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            return _decode(response.status, response.read())
        finally:
            connection.close()

    def _post_document(self, path: Path, caption: str, label: str) -> dict:
        boundary = f"----acr-{uuid.uuid4().hex}"
        safe_name = path.name.replace('"', "'").replace("\r", "").replace("\n", "")
        fields = {
            "chat_id": str(self.config.chat_id),
            "caption": plain_caption(caption),
            "parse_mode": "HTML",
            "disable_content_type_detection": "true",
        }
        prefix = "".join(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n' for key, value in fields.items()
        )
        prefix += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{safe_name}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        )
        head = prefix.encode("utf-8")
        tail = f"\r\n--{boundary}--\r\n".encode()
        connection = self._connection()
        try:
            connection.putrequest("POST", self._path("sendDocument"))
            connection.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
            connection.putheader("Content-Length", str(len(head) + path.stat().st_size + len(tail)))
            connection.endheaders()
            connection.send(head)
            with path.open("rb") as handle, self.progress.step(label, path.stat().st_size) as step:
                body = TrackedReader(handle, step, "waiting for server")
                while chunk := body.read(CHUNK):
                    connection.send(chunk)
                connection.send(tail)
                response = connection.getresponse()
                return _decode(response.status, response.read())
        finally:
            connection.close()

    def send_text(self, text: str) -> list[int]:
        ids = []
        for chunk in split_html(text):
            fields = {
                "chat_id": str(self.config.chat_id),
                "text": chunk,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
            }
            result = self._with_retries(lambda: self._post_form("sendMessage", fields))
            ids.append(int(result.get("message_id", 0)))
        return ids

    def send_document(self, path: Path, caption: str, label: str = "Sending to Telegram") -> int:
        result = self._with_retries(lambda: self._post_document(path, caption, label))
        return int(result.get("message_id", 0))

    def part_count(self, path: Path) -> int:
        return max(1, -(-path.stat().st_size // self.config.max_upload_bytes))

    def send_archive(self, path: Path, metadata_html: str, caption: str) -> list[int]:
        ids = self.send_text(metadata_html)
        if path.stat().st_size <= self.config.max_upload_bytes:
            ids.append(self.send_document(path, caption))
            return ids
        with tempfile.TemporaryDirectory(prefix="acr-telegram-") as tmp:
            parts = _split(path, Path(tmp), self.config.max_upload_bytes)
            for index, part in enumerate(parts, 1):
                position = f"part {index}/{len(parts)}"
                ids.append(self.send_document(part, f"{caption} ({position})", f"Sending to Telegram {position}"))
                part.unlink()
        return ids
