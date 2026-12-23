from __future__ import annotations

import shutil
import sys
import threading
import time
from contextlib import contextmanager
from typing import BinaryIO, Iterator, TextIO

BAR_WIDTH = 24
REFRESH_SECONDS = 0.2
CLEAR_LINE = "\r\x1b[2K"


def human_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def human_time(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


class Step:
    def __init__(self, label: str, total: int | None = None) -> None:
        self.label = label
        self.total = total
        self.done = 0
        self.fraction: float | None = None
        self.detail = ""
        self.started = time.monotonic()

    def advance(self, count: int) -> None:
        self.done += count

    def render(self, width: int) -> str:
        elapsed = time.monotonic() - self.started
        fraction = self.fraction
        detail = self.detail
        if self.total:
            fraction = min(self.done / self.total, 1.0)
            sizes = f"{human_bytes(self.done)} / {human_bytes(self.total)}"
            detail = f"{sizes}  {detail}" if detail else sizes
        parts = [f"  {self.label}"]
        if fraction is not None:
            filled = int(BAR_WIDTH * fraction)
            parts.append(f"[{'#' * filled}{'-' * (BAR_WIDTH - filled)}] {int(fraction * 100):3d}%")
        parts.append(human_time(elapsed))
        if detail:
            parts.append(detail)
        return "  ".join(parts)[: max(width - 1, 1)]


class Progress:
    def __init__(self, stream: TextIO | None = None, enabled: bool | None = None) -> None:
        self.stream = stream or sys.stderr
        self.enabled = self.stream.isatty() if enabled is None else enabled
        self._lock = threading.Lock()

    def _write(self, text: str) -> None:
        self.stream.write(text)
        self.stream.flush()

    def _refresh(self, step: Step, stop: threading.Event) -> None:
        while not stop.wait(REFRESH_SECONDS):
            line = step.render(shutil.get_terminal_size().columns)
            with self._lock:
                self._write(CLEAR_LINE + line)

    @contextmanager
    def step(self, label: str, total: int | None = None) -> Iterator[Step]:
        step = Step(label, total)
        if not self.enabled:
            yield step
            return
        stop = threading.Event()
        thread = threading.Thread(target=self._refresh, args=(step, stop), daemon=True)
        thread.start()
        try:
            yield step
        finally:
            stop.set()
            thread.join()
            self._write(CLEAR_LINE)


class TrackedReader:
    def __init__(self, handle: BinaryIO, step: Step, finished: str = "") -> None:
        self.handle = handle
        self.step = step
        self.finished = finished

    def read(self, size: int = -1) -> bytes:
        data = self.handle.read(size)
        self.step.advance(len(data))
        if not data:
            self.step.detail = self.finished
        return data


SILENT = Progress(enabled=False)
