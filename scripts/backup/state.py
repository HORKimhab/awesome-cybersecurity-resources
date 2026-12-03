from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from .sources import Source

STATE_PATH = Path(__file__).resolve().parents[2] / "data" / "backup" / "state.json"
VERSION = 1


def new_stage() -> dict:
    return {"status": "pending", "attempts": 0}


def stages_for(kind: str) -> dict:
    if kind == "web":
        return {"wayback": new_stage(), "telegram": new_stage()}
    return {"archive": new_stage(), "telegram": new_stage()}


@dataclass
class BackupState:
    entries: dict[str, dict] = field(default_factory=dict)
    ia_backoff: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path = STATE_PATH) -> "BackupState":
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(entries=data.get("entries", {}), ia_backoff=data.get("ia_backoff", {}))

    def save(self, path: Path = STATE_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": VERSION, "ia_backoff": self.ia_backoff, "entries": self.entries}
        text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def sync(self, sources: Iterable[Source], now: str) -> list[str]:
        added: list[str] = []
        current = set()
        for source in sources:
            current.add(source.url)
            entry = self.entries.get(source.url)
            if entry is None:
                self.entries[source.url] = {
                    "kind": source.kind,
                    "name": source.name,
                    "section": source.section,
                    "first_seen": now,
                    "queued_at": now,
                    "in_readme": True,
                    **stages_for(source.kind),
                }
                added.append(source.url)
                continue
            entry.update(name=source.name, section=source.section, in_readme=True)
        for url, entry in self.entries.items():
            if url not in current:
                entry["in_readme"] = False
        return added
