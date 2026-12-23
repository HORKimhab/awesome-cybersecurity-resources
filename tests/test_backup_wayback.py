import unittest
from urllib.parse import parse_qs

from backup.wayback import WaybackClient, WaybackConfig, WaybackDeferred, WaybackError
from tests.fake_http import FakeServer

URL = "https://example.org/tool"


class WaybackTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.client = WaybackClient(
            WaybackConfig(access_key="ak", secret_key="sk", base=self.server.base, poll_interval=0, poll_timeout=5, min_interval=0)
        )

    def test_submits_capture_and_polls_until_success(self):
        self.server.on("POST", "/save", (200, {"url": URL, "job_id": "spn2-1"}))
        self.server.on(
            "GET",
            "/save/status/spn2-1",
            (200, {"status": "pending"}),
            (200, {"status": "success", "timestamp": "20261203010203", "original_url": URL}),
        )
        snapshot = self.client.capture(URL)
        self.assertEqual(snapshot, f"https://web.archive.org/web/20261203010203/{URL}")
        post = self.server.calls("POST")[0]
        self.assertEqual(post.headers["authorization"], "LOW ak:sk")
        self.assertEqual(post.headers["accept"], "application/json")
        form = parse_qs(post.body.decode())
        self.assertEqual(form["url"], [URL])
        self.assertEqual(form["if_not_archived_within"], ["30d"])
        self.assertEqual(len(self.server.calls("GET", "/save/status/")), 2)

    def test_rate_limits_are_deferred(self):
        self.server.on("POST", "/save", (429, {"message": "Too many"}))
        with self.assertRaises(WaybackDeferred):
            self.client.capture(URL)
        other = FakeServer()
        self.addCleanup(other.close)
        other.on("POST", "/save", (200, {"job_id": "spn2-2"}))
        other.on("GET", "/save/status/spn2-2", (200, {"status": "error", "status_ext": "error:too-many-daily-captures"}))
        self.client.config.base = other.base
        with self.assertRaises(WaybackDeferred):
            self.client.capture(URL)

    def test_capture_errors_raise(self):
        self.server.on("POST", "/save", (200, {"job_id": "spn2-3"}))
        self.server.on("GET", "/save/status/spn2-3", (200, {"status": "error", "status_ext": "error:not-found", "message": "404"}))
        with self.assertRaisesRegex(WaybackError, "error:not-found"):
            self.client.capture(URL)

    def test_submission_without_job_id_raises(self):
        self.server.on("POST", "/save", (200, {"message": "bad url"}))
        with self.assertRaisesRegex(WaybackError, "bad url"):
            self.client.capture(URL)

    def test_recent_capture_returns_existing_snapshot(self):
        self.server.on("POST", "/save", (200, {"message": "The same snapshot had been made 270 hours ago."}))
        self.server.on("GET", "/cdx/search/cdx", (200, [["timestamp", "original"], ["20261212010308", f"{URL}/"]]))
        self.assertEqual(self.client.capture(URL), f"https://web.archive.org/web/20261212010308/{URL}/")

    def test_recent_capture_without_usable_snapshot_raises(self):
        self.server.on("POST", "/save", (200, {"message": "The same snapshot had been made 270 hours ago."}))
        self.server.on("GET", "/cdx/search/cdx", (200, []))
        with self.assertRaisesRegex(WaybackError, "same snapshot"):
            self.client.capture(URL)


if __name__ == "__main__":
    unittest.main()
