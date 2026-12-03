import tempfile
import unittest
from urllib.parse import parse_qs
from pathlib import Path

from backup.archive_org import ArchiveOrgClient, ArchiveOrgConfig
from backup.github import GitHubClient
from backup.runner import MAX_DEFERRALS, Clients, Options, Runner, Settings
from backup.sources import Source
from backup.state import BackupState
from backup.telegram import TelegramClient, TelegramConfig
from backup.wayback import WaybackClient, WaybackConfig
from tests.fake_http import FakeServer
from tests.test_backup_packager import add_commit, head, make_repo

TOKEN = "1:t"
REPO = Source("https://github.com/owner/repo", "github_repo", "Repo Tool", "Scanning")
REPO2 = Source("https://github.com/owner/other", "github_repo", "Other", "Scanning")
WEB = Source("https://example.org/tool", "web", "Web Tool", "OSINT")


def ok(message_id):
    return (200, {"ok": True, "result": {"message_id": message_id}})


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.remote = make_repo(self.root)
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.server.on("GET", "/metadata/", (200, {}))
        self.server.on("PUT", "/acr-", (200, b""))
        self.server.on("POST", "/save", (200, {"job_id": "j1"}))
        self.server.on("GET", "/save/status/j1", (200, {"status": "success", "timestamp": "20261203000000", "original_url": WEB.url}))
        self.server.on("POST", f"/bot{TOKEN}/sendMessage", ok(100))
        self.server.on("POST", f"/bot{TOKEN}/sendDocument", ok(101))
        self.state_path = self.root / "state.json"
        self.times = iter(f"2026-12-03T00:00:{i:02d}Z" for i in range(60))

    def clients(self, telegram=True):
        base = self.server.base
        return Clients(
            archive=ArchiveOrgClient(ArchiveOrgConfig("ak", "sk", "", base, base, retries=1, retry_delay=0)),
            wayback=WaybackClient(WaybackConfig("ak", "sk", base, poll_interval=0, min_interval=0)),
            telegram=TelegramClient(TelegramConfig(TOKEN, "@chan", base, min_interval=0, retry_delay=0)) if telegram else None,
            github=GitHubClient(api_base=base),
        )

    def runner(self, sources, clients=None, state=None):
        settings = Settings(
            password="pw",
            password_hint="pw is documented",
            work_dir=self.root / "work",
            clone_url_for=lambda url: self.remote,
        )
        state = state or BackupState.load(self.state_path)
        return Runner(state, self.state_path, sources, clients or self.clients(), settings, now=lambda: next(self.times), log=lambda *_: None)

    def test_backs_up_repo_and_web_sources_end_to_end(self):
        report = self.runner([REPO, WEB]).run(Options(limit=10))
        self.assertEqual((report.progressed, report.deferred, report.failed), (2, 0, 0))
        state = BackupState.load(self.state_path)
        repo = state.entries[REPO.url]
        self.assertEqual(repo["archive"]["status"], "success")
        self.assertEqual(repo["archive"]["identifier"], "acr-owner-repo")
        self.assertRegex(repo["archive"]["file"], r"^owner-repo-[0-9a-f]{7}\.zip\.enc$")
        self.assertEqual(repo["telegram"]["status"], "success")
        self.assertEqual(repo["telegram"]["message_ids"], [100, 101])
        self.assertEqual(repo["telegram"]["links"][0], "https://t.me/chan/100")
        web = state.entries[WEB.url]
        self.assertEqual(web["wayback"]["snapshot_url"], f"https://web.archive.org/web/20261203000000/{WEB.url}")
        self.assertEqual(web["telegram"]["status"], "success")
        repo_post = self.server.calls("POST", f"/bot{TOKEN}/sendMessage")[0].body.decode()
        self.assertIn("acr-owner-repo", repo_post)
        self.assertEqual(len(self.server.calls("PUT")), 1)
        self.assertFalse(any((self.root / "work").glob("*.zip.enc")))

    def test_archive_503_defers_ia_for_the_run_but_still_posts_to_telegram(self):
        self.server.routes[("PUT", "/acr-")] = [(503, b"slow")]
        report = self.runner([REPO, REPO2]).run(Options(limit=10))
        state = BackupState.load(self.state_path)
        self.assertEqual(len(self.server.calls("PUT")), 1)
        self.assertEqual(state.entries[REPO.url]["archive"]["status"], "deferred")
        self.assertEqual(state.entries[REPO2.url]["archive"]["status"], "pending")
        self.assertEqual(state.ia_backoff["level"], 1)
        self.assertEqual(state.entries[REPO.url]["telegram"]["status"], "success")
        self.assertEqual(state.entries[REPO2.url]["telegram"]["status"], "success")
        self.assertEqual(report.deferred, 1)
        report = self.runner([REPO, REPO2]).run(Options(limit=10, only="repo"))
        self.assertTrue(report.blocked)

    def test_newest_sources_first_and_limit(self):
        state = BackupState.load(self.state_path)
        state.sync([REPO], now="2026-12-01T00:00:00Z")
        report = self.runner([REPO, WEB], state=state).run(Options(limit=1))
        state = BackupState.load(self.state_path)
        self.assertEqual(report.processed, 1)
        self.assertEqual(state.entries[WEB.url]["telegram"]["status"], "success")
        self.assertEqual(state.entries[REPO.url]["archive"]["status"], "pending")

    def test_missing_telegram_leaves_stage_pending(self):
        self.runner([REPO], clients=self.clients(telegram=False)).run(Options(limit=10))
        state = BackupState.load(self.state_path)
        self.assertEqual(state.entries[REPO.url]["archive"]["status"], "success")
        self.assertEqual(state.entries[REPO.url]["telegram"]["status"], "pending")

    def test_existing_archive_skips_upload(self):
        self.server.routes[("GET", "/metadata/")] = [(200, {"files": [{"name": "owner-repo-1234567.zip.enc", "size": "9"}]})]
        self.runner([REPO], clients=self.clients(telegram=False)).run(Options(limit=10))
        state = BackupState.load(self.state_path)
        self.assertEqual(state.entries[REPO.url]["archive"]["file"], "owner-repo-1234567.zip.enc")
        self.assertEqual(self.server.calls("PUT"), [])

    def test_failures_are_retried_later(self):
        self.server.routes[("PUT", "/acr-")] = [(400, b"bad")]
        report = self.runner([REPO], clients=self.clients(telegram=False)).run(Options(limit=10))
        self.assertEqual(report.failed, 1)
        archive = BackupState.load(self.state_path).entries[REPO.url]["archive"]
        self.assertEqual((archive["status"], archive["attempts"]), ("failed", 1))
        self.assertIn("HTTP 400", archive["last_error"])
        self.assertGreater(archive["next_attempt_at"], "2026-12-03T00:00:00Z")
        report = self.runner([REPO], clients=self.clients(telegram=False)).run(Options(limit=10))
        self.assertEqual(report.processed, 0)

    def test_deferrals_do_not_exhaust_retry_attempts(self):
        state = BackupState.load(self.state_path)
        state.sync([WEB], now="2026-12-01T00:00:00Z")
        for _ in range(8):
            self.server.routes[("POST", "/save")] = [(429, {"message": "slow"})]
            runner = self.runner([WEB], clients=self.clients(telegram=False), state=state)
            runner.run(Options(limit=10))
            state.entries[WEB.url]["wayback"]["next_attempt_at"] = "2026-01-01T00:00:00Z"
        wayback = state.entries[WEB.url]["wayback"]
        self.assertEqual((wayback["status"], wayback["attempts"], wayback["deferrals"]), ("deferred", 0, 8))

    def test_telegram_sends_the_commit_that_was_archived(self):
        archived = head(self.root)
        add_commit(self.root)
        state = BackupState.load(self.state_path)
        state.sync([REPO], now="2026-12-01T00:00:00Z")
        state.entries[REPO.url]["archive"].update(status="success", sha=archived, file=f"owner-repo-{archived[:7]}.zip.enc")
        self.runner([REPO], state=state).run(Options(limit=10))
        upload = self.server.calls("POST", f"/bot{TOKEN}/sendDocument")[0]
        self.assertIn(f'filename="owner-repo-{archived[:7]}.zip.enc"'.encode(), upload.body)

    def test_web_post_goes_out_after_repeated_wayback_deferrals(self):
        self.server.routes[("POST", "/save")] = [(429, {"message": "slow"})]
        state = BackupState.load(self.state_path)
        state.sync([WEB], now="2026-12-01T00:00:00Z")
        for _ in range(MAX_DEFERRALS):
            state.entries[WEB.url]["wayback"]["next_attempt_at"] = "2026-01-01T00:00:00Z"
            self.assertEqual(state.entries[WEB.url]["telegram"]["status"], "pending")
            self.runner([WEB], state=state).run(Options(limit=10))
        self.assertEqual(state.entries[WEB.url]["telegram"]["status"], "success")
        self.assertEqual(state.entries[WEB.url]["wayback"]["status"], "deferred")
        post = parse_qs(self.server.calls("POST", f"/bot{TOKEN}/sendMessage")[0].body.decode())["text"][0]
        self.assertNotIn("Wayback", post)

    def test_web_waiting_on_deferred_wayback_is_not_planned(self):
        state = BackupState.load(self.state_path)
        state.sync([WEB], now="2026-12-01T00:00:00Z")
        state.entries[WEB.url]["wayback"].update(status="deferred", deferrals=1, next_attempt_at="2099-01-01T00:00:00Z")
        report = self.runner([WEB], state=state).run(Options(limit=10))
        self.assertEqual(report.planned, [])

    def test_oversized_repo_is_skipped_before_cloning(self):
        self.server.on("GET", "/repos/owner/repo", (200, {"size": 5_000_000}))
        self.remote = (self.root / "missing.git").as_uri()
        self.runner([REPO]).run(Options(limit=10))
        entry = BackupState.load(self.state_path).entries[REPO.url]
        self.assertEqual(entry["archive"]["status"], "skipped")
        self.assertIn("above limit", entry["archive"]["last_error"])
        self.assertEqual(entry["telegram"]["status"], "success")
        self.assertEqual(self.server.calls("POST", f"/bot{TOKEN}/sendDocument"), [])

    def test_dry_run_makes_no_calls_and_writes_nothing(self):
        runner = self.runner([REPO, WEB])
        report = runner.run(Options(limit=10, dry_run=True))
        self.assertEqual(report.planned, [REPO.url, WEB.url])
        self.assertEqual(self.server.requests, [])
        self.assertFalse(self.state_path.exists())
        offline = Runner(BackupState(), self.state_path, [WEB], Clients(), runner.settings, now=lambda: next(self.times), log=lambda *_: None)
        self.assertEqual(offline.run(Options(limit=10, dry_run=True)).planned, [WEB.url])


if __name__ == "__main__":
    unittest.main()
