from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_MAX_BYTES = 2 * 1024**3
CLONE_TIMEOUT = 1800
FIXED_DATE = (1980, 1, 1, 0, 0, 0)
COPY_CHUNK = 1024 * 1024
ZIP64_THRESHOLD = 2**31


class PackageError(RuntimeError):
    def __init__(self, message: str, skip: bool = False) -> None:
        super().__init__(message)
        self.skip = skip


@dataclass(frozen=True)
class Package:
    path: Path
    filename: str
    sha: str
    size: int
    skipped_files: tuple[str, ...] = ()
    ref_missing: bool = False


def _segments(source_url: str) -> list[str]:
    return [s for s in urlsplit(source_url).path.split("/") if s]


def artifact_slug(source_url: str) -> str:
    segments = _segments(source_url)
    if urlsplit(source_url).netloc == "gist.github.com":
        return f"gist-{segments[-1]}"
    return f"{segments[0]}-{segments[1]}"


def clone_url(source_url: str) -> str:
    if urlsplit(source_url).netloc == "gist.github.com":
        return f"https://gist.github.com/{_segments(source_url)[-1]}.git"
    return f"{source_url}.git"


def _run(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **kwargs.pop("env", {})}
    return subprocess.run(args, capture_output=True, text=True, env=env, **kwargs)


def _clone(url: str, dest: Path) -> str:
    try:
        result = _run(
            ["git", "clone", "--quiet", "--depth", "1", "--single-branch", "--no-tags", url, str(dest)],
            timeout=CLONE_TIMEOUT,
        )
    except subprocess.TimeoutExpired as exc:
        raise PackageError(f"clone timed out after {CLONE_TIMEOUT}s") from exc
    if result.returncode != 0:
        lines = [line for line in result.stderr.strip().splitlines() if line.strip()]
        raise PackageError(f"clone failed: {lines[-1] if lines else result.returncode}")
    head = _run(["git", "rev-parse", "HEAD"], cwd=dest)
    if head.returncode != 0:
        raise PackageError("clone has no commits")
    return head.stdout.strip()


def _checkout(dest: Path, ref: str) -> str | None:
    fetch = _run(["git", "fetch", "--quiet", "--depth", "1", "origin", ref], cwd=dest, timeout=CLONE_TIMEOUT)
    if fetch.returncode != 0:
        return None
    checkout = _run(["git", "checkout", "--quiet", "--detach", "FETCH_HEAD"], cwd=dest)
    if checkout.returncode != 0:
        return None
    return _run(["git", "rev-parse", "HEAD"], cwd=dest).stdout.strip()


def _tree_files(root: Path) -> list[Path]:
    files = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        base = Path(dirpath)
        for name in sorted(filenames):
            files.append(base / name)
        for name in dirnames:
            if (base / name).is_symlink():
                files.append(base / name)
    return sorted(files)


def _tree_size(files: list[Path]) -> int:
    return sum(f.lstat().st_size for f in files)


def _zip(root: Path, files: list[Path], prefix: str, dest: Path) -> list[str]:
    skipped = []
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            arcname = f"{prefix}/{path.relative_to(root).as_posix()}"
            info = zipfile.ZipInfo(arcname, date_time=FIXED_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            try:
                if path.is_symlink():
                    info.external_attr = (0o120777 << 16)
                    archive.writestr(info, os.readlink(path))
                    continue
                stat = path.stat()
                info.external_attr = ((0o100000 | (stat.st_mode & 0o777)) << 16)
                info.file_size = stat.st_size
                with path.open("rb") as source, archive.open(info, "w", force_zip64=stat.st_size >= ZIP64_THRESHOLD) as target:
                    shutil.copyfileobj(source, target, COPY_CHUNK)
            except OSError:
                skipped.append(arcname)
    return skipped


def _encrypt(source: Path, dest: Path, password: str) -> None:
    result = _run(
        ["openssl", "enc", "-aes-256-cbc", "-salt", "-pbkdf2", "-in", str(source), "-out", str(dest), "-pass", "env:BACKUP_ARCHIVE_PASSWORD"],
        env={"BACKUP_ARCHIVE_PASSWORD": password},
    )
    if result.returncode != 0:
        dest.unlink(missing_ok=True)
        raise PackageError(f"encryption failed: {result.stderr.strip()}")


def package_repo(
    url: str,
    slug: str,
    output_dir: Path,
    password: str,
    max_bytes: int = DEFAULT_MAX_BYTES,
    ref: str | None = None,
) -> Package:
    with tempfile.TemporaryDirectory(prefix="acr-backup-") as tmp:
        work = Path(tmp)
        checkout = work / "repo"
        sha = _clone(url, checkout)
        ref_missing = False
        if ref and not sha.startswith(ref):
            pinned = _checkout(checkout, ref)
            if pinned:
                sha = pinned
            else:
                ref_missing = True
        files = _tree_files(checkout)
        size = _tree_size(files)
        if size > max_bytes:
            raise PackageError(f"repository is {size} bytes, above limit {max_bytes}", skip=True)
        plain = work / f"{slug}.zip"
        skipped = _zip(checkout, files, slug, plain)
        shutil.rmtree(checkout, ignore_errors=True)
        filename = f"{slug}-{sha[:7]}.zip.enc"
        output_dir.mkdir(parents=True, exist_ok=True)
        target = output_dir / filename
        _encrypt(plain, target, password)
    return Package(
        path=target,
        filename=filename,
        sha=sha,
        size=target.stat().st_size,
        skipped_files=tuple(skipped),
        ref_missing=ref_missing,
    )
