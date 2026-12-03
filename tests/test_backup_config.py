import tempfile
import unittest
from pathlib import Path

from backup.config import DEFAULT_PASSWORD, clients_from_env, load_env_file, settings_from_env


class ConfigTest(unittest.TestCase):
    def test_missing_secrets_disable_stages(self):
        clients = clients_from_env({})
        self.assertIsNone(clients.archive)
        self.assertIsNone(clients.wayback)
        self.assertIsNone(clients.telegram)

    def test_secrets_enable_clients_with_overrides(self):
        clients = clients_from_env(
            {
                "ARCHIVE_ORG_ACCESS_KEY": "ak",
                "ARCHIVE_ORG_SECRET_KEY": "sk",
                "ARCHIVE_ORG_COLLECTION": "col",
                "TELEGRAM_BOT_TOKEN": "t",
                "TELEGRAM_CHAT_ID": "@c",
                "TELEGRAM_MAX_UPLOAD_BYTES": "1000",
            }
        )
        self.assertEqual(clients.archive.config.collection, "col")
        self.assertEqual(clients.wayback.config.access_key, "ak")
        self.assertEqual(clients.telegram.config.max_upload_bytes, 1000)

    def test_settings_defaults_and_overrides(self):
        settings = settings_from_env({})
        self.assertEqual(settings.password, DEFAULT_PASSWORD)
        settings = settings_from_env({"BACKUP_ARCHIVE_PASSWORD": "x", "BACKUP_MAX_REPO_BYTES": "10", "BACKUP_WORK_DIR": "/tmp/w"})
        self.assertEqual((settings.password, settings.max_repo_bytes, settings.work_dir), ("x", 10, Path("/tmp/w")))

    def test_env_file_does_not_override_existing_values(self):
        path = Path(tempfile.mkdtemp()) / ".env"
        path.write_text("# c\nA=1\nB='two words'\nexport C=\"3\"\n\nBAD LINE\n")
        env = {"A": "keep"}
        load_env_file(path, env)
        self.assertEqual(env, {"A": "keep", "B": "two words", "C": "3"})


if __name__ == "__main__":
    unittest.main()
