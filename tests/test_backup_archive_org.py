import tempfile
import unittest
from pathlib import Path

from backup.archive_org import (
    ArchiveDeferred,
    ArchiveError,
    ArchiveOrgClient,
    ArchiveOrgConfig,
    apply_backoff,
    backoff_active,
    item_identifier,
)
from tests.fake_http import FakeServer

ID = "acr-owner-repo"


class ArchiveOrgTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.file = Path(tempfile.mkdtemp()) / "owner-repo-abc1234.zip.enc"
        self.file.write_bytes(b"x" * 3000)
        self.client = ArchiveOrgClient(
            ArchiveOrgConfig(
                access_key="ak",
                secret_key="sk",
                collection="acr-collection",
                s3_base=self.server.base,
                metadata_base=self.server.base,
                retries=3,
                retry_delay=0,
            )
        )
        self.meta = {"title": "Tool – ünïcode", "source-url": "https://github.com/owner/repo"}

    def test_identifier_is_sanitized(self):
        self.assertEqual(item_identifier("Owner_X-Repo.Name"), "acr-owner_x-repo.name")
        self.assertEqual(item_identifier("a@b!c"), "acr-a-b-c")
        self.assertLessEqual(len(item_identifier("x" * 300)), 100)

    def test_uploads_new_item_with_auth_and_metadata_headers(self):
        self.server.on("GET", f"/metadata/{ID}", (200, {}))
        self.server.on("PUT", f"/{ID}/", (200, b""))
        result = self.client.upload(ID, self.file, self.meta)
        self.assertEqual(result.status, "uploaded")
        self.assertEqual(result.url, f"https://archive.org/details/{ID}")
        put = self.server.calls("PUT")[0]
        self.assertEqual(put.path, f"/{ID}/owner-repo-abc1234.zip.enc")
        self.assertEqual(put.body, b"x" * 3000)
        self.assertEqual(put.headers["authorization"], "LOW ak:sk")
        self.assertEqual(put.headers["x-archive-auto-make-bucket"], "1")
        self.assertEqual(put.headers["x-archive-meta-collection"], "acr-collection")
        self.assertEqual(put.headers["x-archive-meta-mediatype"], "data")
        self.assertTrue(put.headers["x-archive-meta-title"].startswith("uri("))

    def test_existing_item_with_archive_file_is_not_reuploaded(self):
        self.server.on("GET", f"/metadata/{ID}", (200, {"files": [{"name": "owner-repo-0000000.zip.enc", "size": "10"}]}))
        result = self.client.upload(ID, self.file, self.meta)
        self.assertEqual(result.status, "exists")
        self.assertEqual(result.filename, "owner-repo-0000000.zip.enc")
        self.assertEqual(self.server.calls("PUT"), [])

    def test_failure_rechecks_remote_before_retrying(self):
        self.server.on(
            "GET",
            f"/metadata/{ID}",
            (200, {}),
            (200, {"files": [{"name": self.file.name, "size": "3000"}]}),
        )
        self.server.on("PUT", f"/{ID}/", (500, b"boom"))
        result = self.client.upload(ID, self.file, self.meta)
        self.assertEqual(result.status, "uploaded")
        self.assertEqual(len(self.server.calls("PUT")), 1)

    def test_403_retries_once_without_collection(self):
        self.server.on("GET", f"/metadata/{ID}", (200, {}))
        self.server.on("PUT", f"/{ID}/", (403, b"no"), (200, b""))
        self.client.upload(ID, self.file, self.meta)
        puts = self.server.calls("PUT")
        self.assertIn("x-archive-meta-collection", puts[0].headers)
        self.assertNotIn("x-archive-meta-collection", puts[1].headers)

    def test_503_defers_and_persistent_errors_raise(self):
        self.server.on("GET", f"/metadata/{ID}", (200, {}))
        self.server.on("PUT", f"/{ID}/", (503, b"slow down"))
        with self.assertRaises(ArchiveDeferred):
            self.client.upload(ID, self.file, self.meta)
        other = FakeServer()
        self.addCleanup(other.close)
        other.on("GET", f"/metadata/{ID}", (200, {}))
        other.on("PUT", f"/{ID}/", (500, b"boom"))
        self.client.config.s3_base = self.client.config.metadata_base = other.base
        with self.assertRaises(ArchiveError):
            self.client.upload(ID, self.file, self.meta)
        self.assertEqual(len(other.calls("PUT")), 3)

    def test_backoff_ladder(self):
        backoff = {}
        apply_backoff(backoff, "2026-12-03T00:00:00Z")
        self.assertEqual(backoff, {"level": 1, "until": "2026-12-03T01:00:00Z"})
        self.assertTrue(backoff_active(backoff, "2026-12-03T00:30:00Z"))
        self.assertFalse(backoff_active(backoff, "2026-12-03T01:00:00Z"))
        apply_backoff(backoff, "2026-12-03T01:00:00Z")
        self.assertEqual(backoff["until"], "2026-12-03T07:00:00Z")
        apply_backoff(backoff, "2026-12-03T07:00:00Z")
        apply_backoff(backoff, "2026-12-04T07:00:00Z")
        self.assertEqual(backoff, {"level": 3, "until": "2026-12-05T07:00:00Z"})


if __name__ == "__main__":
    unittest.main()
