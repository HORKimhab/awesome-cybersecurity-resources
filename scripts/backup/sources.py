from __future__ import annotations

import argparse
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

README_PATH = Path(__file__).resolve().parents[2] / "README.md"
EXCLUDED_SECTIONS = {"donate"}
EXCLUDED_LABELS = {"topics"}
EXCLUDED_PREFIXES = ("https://gitlab.com/parrotsec/",)
GITHUB_RESERVED = {
    "about", "apps", "collections", "enterprise", "events", "explore", "features", "login",
    "marketplace", "orgs", "pricing", "security", "settings", "sponsors", "topics", "users",
}
LINK_LINE = re.compile(
    r"^-\s+(?:(?P<label>[^:\n\[]+?):\s+)?(?:\[[^\]]*\]\((?P<md>https?://[^)\s]+)\)|(?P<url>https?://\S+))\s*$"
)
GIST_ID = re.compile(r"^[0-9a-f]{20,}$")


@dataclass(frozen=True)
class Source:
    url: str
    kind: str
    name: str
    section: str


def normalize(raw: str) -> tuple[str, str] | None:
    parts = urlsplit(raw.strip().rstrip(").,>"))
    host = parts.netloc.lower().removeprefix("www.")
    segments = [s for s in parts.path.split("/") if s]
    if host == "github.com":
        if len(segments) < 2 or segments[0].lower() in GITHUB_RESERVED:
            return None
        repo = segments[1].removesuffix(".git")
        return f"https://github.com/{segments[0].lower()}/{repo.lower()}", "github_repo"
    if host == "gist.github.com":
        gist = next((s for s in reversed(segments) if GIST_ID.match(s.lower())), None)
        if gist is None:
            return None
        owner = segments[0] + "/" if len(segments) > 1 else ""
        return f"https://gist.github.com/{owner}{gist.lower()}", "gist"
    path = parts.path.rstrip("/")
    query = f"?{parts.query}" if parts.query else ""
    url = f"{parts.scheme.lower()}://{parts.netloc.lower()}{path}{query}"
    if url.startswith(EXCLUDED_PREFIXES):
        return None
    return url, "web"


def extract_sources(text: str) -> list[Source]:
    section = ""
    name = ""
    seen: dict[str, Source] = {}
    for line in text.splitlines():
        if line.startswith("## "):
            section, name = line[3:].strip(), ""
            continue
        if line.startswith("### "):
            name = line[4:].strip()
            continue
        if section.lower() in EXCLUDED_SECTIONS:
            continue
        match = LINK_LINE.match(line.strip())
        if not match or (match["label"] or "").strip().lower() in EXCLUDED_LABELS:
            continue
        normalized = normalize(match["md"] or match["url"])
        if normalized is None:
            continue
        url, kind = normalized
        seen.setdefault(url, Source(url=url, kind=kind, name=name, section=section))
    return list(seen.values())


def load_sources(path: Path = README_PATH) -> list[Source]:
    return extract_sources(path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="List backup sources extracted from README.md")
    parser.add_argument("--readme", type=Path, default=README_PATH)
    parser.add_argument("--stats", action="store_true")
    args = parser.parse_args()
    sources = load_sources(args.readme)
    if args.stats:
        print(f"total {len(sources)}")
        for kind, count in Counter(s.kind for s in sources).most_common():
            print(f"kind {kind} {count}")
        hosts = Counter(urlsplit(s.url).netloc for s in sources)
        for host, count in hosts.most_common(15):
            print(f"host {host} {count}")
        return
    for source in sources:
        print(f"{source.kind}\t{source.url}\t{source.section}\t{source.name}")


if __name__ == "__main__":
    main()
