import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from backup.packager import PackageError, artifact_slug, clone_url, package_repo

PASSWORD = "test-password"


def git(*args, cwd):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(root: Path) -> str:
    work = root / "src"
    work.mkdir()
    git("init", "-q", "-b", "main", cwd=work)
    (work / "README.md").write_text("hello\n")
    (work / "tool").mkdir()
    (work / "tool" / "run.py").write_text("print(1)\n")
    os.symlink("README.md", work / "link.md")
    git("add", ".", cwd=work)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init", cwd=work)
    bare = root / "bare.git"
    git("clone", "-q", "--bare", str(work), str(bare), cwd=root)
    git("config", "uploadpack.allowReachableSHA1InWant", "true", cwd=bare)
    return bare.as_uri()


def add_commit(root: Path) -> str:
    work = root / "src"
    (work / "NEW.md").write_text("new\n")
    git("add", ".", cwd=work)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "second", cwd=work)
    git("push", "-q", str(root / "bare.git"), "HEAD:main", cwd=work)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=work, check=True, capture_output=True, text=True).stdout.strip()


def head(root: Path) -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root / "src", check=True, capture_output=True, text=True).stdout.strip()


def decrypt(path: Path, out: Path):
    subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", str(path), "-out", str(out), "-pass", f"pass:{PASSWORD}"],
        check=True,
    )


class PackagerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.remote = make_repo(self.root)
        self.out = self.root / "out"

    def test_naming_for_repos_and_gists(self):
        self.assertEqual(artifact_slug("https://github.com/owner/repo"), "owner-repo")
        self.assertEqual(clone_url("https://github.com/owner/repo"), "https://github.com/owner/repo.git")
        gist = "https://gist.github.com/h4x0r-dz/be69c7533075ab0d3f0c9b97f7c93a59"
        self.assertEqual(artifact_slug(gist), "gist-be69c7533075ab0d3f0c9b97f7c93a59")
        self.assertEqual(clone_url(gist), "https://gist.github.com/be69c7533075ab0d3f0c9b97f7c93a59.git")

    def test_packages_encrypted_zip_named_by_commit_without_git_dir(self):
        package = package_repo(self.remote, "owner-repo", self.out, PASSWORD)
        self.assertRegex(package.filename, r"^owner-repo-[0-9a-f]{7}\.zip\.enc$")
        self.assertEqual(package.path.name, package.filename)
        self.assertEqual(package.size, package.path.stat().st_size)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), [package.filename])
        plain = self.root / "plain.zip"
        decrypt(package.path, plain)
        with zipfile.ZipFile(plain) as archive:
            names = sorted(archive.namelist())
            self.assertEqual(names, ["owner-repo/README.md", "owner-repo/link.md", "owner-repo/tool/run.py"])
            link = archive.getinfo("owner-repo/link.md")
            self.assertEqual((link.external_attr >> 16) & 0o170000, 0o120000)
            self.assertEqual(archive.read(link), b"README.md")

    def test_large_files_round_trip(self):
        work = self.root / "src"
        payload = os.urandom(3 * 1024 * 1024)
        (work / "big.bin").write_bytes(payload)
        git("add", ".", cwd=work)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "big", cwd=work)
        git("push", "-q", str(self.root / "bare.git"), "HEAD:main", cwd=work)
        package = package_repo(self.remote, "owner-repo", self.out, PASSWORD)
        plain = self.root / "plain.zip"
        decrypt(package.path, plain)
        with zipfile.ZipFile(plain) as archive:
            self.assertEqual(archive.read("owner-repo/big.bin"), payload)

    def test_rebuild_has_same_name_and_size(self):
        first = package_repo(self.remote, "owner-repo", self.out, PASSWORD)
        first.path.unlink()
        second = package_repo(self.remote, "owner-repo", self.out, PASSWORD)
        self.assertEqual((first.filename, first.size), (second.filename, second.size))

    def test_packages_requested_commit_and_falls_back_to_head(self):
        first = head(self.root)
        second = add_commit(self.root)
        package = package_repo(self.remote, "owner-repo", self.out, PASSWORD, ref=first)
        self.assertEqual((package.sha, package.ref_missing), (first, False))
        plain = self.root / "plain.zip"
        decrypt(package.path, plain)
        with zipfile.ZipFile(plain) as archive:
            self.assertNotIn("owner-repo/NEW.md", archive.namelist())
        fallback = package_repo(self.remote, "owner-repo", self.out, PASSWORD, ref="0" * 40)
        self.assertEqual((fallback.sha, fallback.ref_missing), (second, True))

    def test_missing_repo_fails_and_oversized_repo_is_skipped(self):
        with self.assertRaises(PackageError) as missing:
            package_repo((self.root / "nope.git").as_uri(), "x-y", self.out, PASSWORD)
        self.assertFalse(missing.exception.skip)
        with self.assertRaises(PackageError) as big:
            package_repo(self.remote, "owner-repo", self.out, PASSWORD, max_bytes=5)
        self.assertTrue(big.exception.skip)
        self.assertFalse(self.out.exists() and any(self.out.iterdir()))


if __name__ == "__main__":
    unittest.main()
