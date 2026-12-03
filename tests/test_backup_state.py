import tempfile
import unittest
from pathlib import Path

from backup.sources import Source
from backup.state import BackupState

REPO = Source("https://github.com/a/b", "github_repo", "B", "Scanning")
WEB = Source("https://example.org/tool", "web", "Tool", "OSINT")


class BackupStateTest(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "data" / "state.json"

    def test_missing_file_loads_empty(self):
        state = BackupState.load(self.path)
        self.assertEqual(state.entries, {})
        self.assertEqual(state.ia_backoff, {})

    def test_sync_adds_new_sources_with_stages_for_their_kind(self):
        state = BackupState.load(self.path)
        added = state.sync([REPO, WEB], now="2026-12-03T00:00:00Z")
        self.assertEqual(added, [REPO.url, WEB.url])
        repo = state.entries[REPO.url]
        self.assertEqual(repo["queued_at"], "2026-12-03T00:00:00Z")
        self.assertTrue(repo["in_readme"])
        self.assertEqual(repo["archive"]["status"], "pending")
        self.assertEqual(repo["telegram"]["status"], "pending")
        self.assertNotIn("wayback", repo)
        self.assertEqual(state.entries[WEB.url]["wayback"]["status"], "pending")
        self.assertNotIn("archive", state.entries[WEB.url])

    def test_sync_keeps_progress_and_marks_removed_sources(self):
        state = BackupState.load(self.path)
        state.sync([REPO, WEB], now="2026-12-03T00:00:00Z")
        state.entries[REPO.url]["archive"]["status"] = "success"
        added = state.sync([REPO], now="2026-12-04T00:00:00Z")
        self.assertEqual(added, [])
        self.assertEqual(state.entries[REPO.url]["archive"]["status"], "success")
        self.assertEqual(state.entries[REPO.url]["queued_at"], "2026-12-03T00:00:00Z")
        self.assertFalse(state.entries[WEB.url]["in_readme"])
        state.sync([REPO, WEB], now="2026-12-05T00:00:00Z")
        self.assertTrue(state.entries[WEB.url]["in_readme"])

    def test_save_round_trips_and_is_stable(self):
        state = BackupState.load(self.path)
        state.sync([WEB, REPO], now="2026-12-03T00:00:00Z")
        state.ia_backoff["unknown"] = {"level": 1, "until": "2026-12-03T01:00:00Z"}
        state.save(self.path)
        first = self.path.read_bytes()
        reloaded = BackupState.load(self.path)
        self.assertEqual(reloaded.entries, state.entries)
        self.assertEqual(reloaded.ia_backoff, state.ia_backoff)
        reloaded.save(self.path)
        self.assertEqual(self.path.read_bytes(), first)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()
