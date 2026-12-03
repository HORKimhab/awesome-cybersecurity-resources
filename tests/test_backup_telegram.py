import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs

from backup.telegram import (
    TelegramClient,
    TelegramConfig,
    TelegramError,
    format_repo_post,
    format_web_post,
    message_link,
)
from tests.fake_http import FakeServer

TOKEN = "123:abc"


def ok(message_id):
    return (200, {"ok": True, "result": {"message_id": message_id}})


class TelegramTest(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.addCleanup(self.server.close)
        self.client = TelegramClient(
            TelegramConfig(bot_token=TOKEN, chat_id="@acr_backup", base=self.server.base, max_upload_bytes=1000, min_interval=0, retry_delay=0)
        )
        self.file = Path(tempfile.mkdtemp()) / "owner-repo-abc1234.zip.enc"

    def test_send_text_uses_html_and_splits_long_messages(self):
        self.server.on("POST", f"/bot{TOKEN}/sendMessage", ok(1), ok(2))
        ids = self.client.send_text("a" * 5000)
        self.assertEqual(ids, [1, 2])
        first = parse_qs(self.server.calls("POST")[0].body.decode())
        self.assertEqual(first["chat_id"], ["@acr_backup"])
        self.assertEqual(first["parse_mode"], ["HTML"])
        self.assertEqual(first["disable_web_page_preview"], ["true"])
        self.assertEqual(len(first["text"][0]), 4096)

    def test_small_archive_is_one_document_after_metadata(self):
        self.file.write_bytes(b"z" * 600)
        self.server.on("POST", f"/bot{TOKEN}/sendMessage", ok(10))
        self.server.on("POST", f"/bot{TOKEN}/sendDocument", ok(11))
        ids = self.client.send_archive(self.file, "<b>meta</b>", "caption")
        self.assertEqual(ids, [10, 11])
        upload = self.server.calls("POST", f"/bot{TOKEN}/sendDocument")[0]
        self.assertTrue(upload.headers["content-type"].startswith("multipart/form-data; boundary="))
        self.assertIn(b'filename="owner-repo-abc1234.zip.enc"', upload.body)
        self.assertIn(b"z" * 600, upload.body)
        self.assertIn(b"disable_content_type_detection", upload.body)

    def test_large_archive_is_split_into_parts(self):
        self.file.write_bytes(b"a" * 1000 + b"b" * 1000 + b"c" * 500)
        self.server.on("POST", f"/bot{TOKEN}/sendMessage", ok(20))
        self.server.on("POST", f"/bot{TOKEN}/sendDocument", ok(21), ok(22), ok(23))
        ids = self.client.send_archive(self.file, "meta", "caption")
        self.assertEqual(ids, [20, 21, 22, 23])
        bodies = [c.body for c in self.server.calls("POST", f"/bot{TOKEN}/sendDocument")]
        self.assertIn(b'filename="owner-repo-abc1234.zip.enc.part-001-of-003"', bodies[0])
        self.assertIn(b"b" * 1000, bodies[1])
        self.assertIn(b'filename="owner-repo-abc1234.zip.enc.part-003-of-003"', bodies[2])
        self.assertEqual(sorted(p.name for p in self.file.parent.iterdir()), [self.file.name])

    def test_retries_after_429_and_fails_on_bad_request(self):
        self.server.on(
            "POST",
            f"/bot{TOKEN}/sendMessage",
            (429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 0}}),
            ok(5),
        )
        self.assertEqual(self.client.send_text("hi"), [5])
        other = FakeServer()
        self.addCleanup(other.close)
        other.on("POST", f"/bot{TOKEN}/sendMessage", (400, {"ok": False, "description": "Bad Request: chat not found"}))
        self.client.config.base = other.base
        with self.assertRaisesRegex(TelegramError, "chat not found"):
            self.client.send_text("hi")
        self.assertEqual(len(other.calls("POST")), 1)

    def test_formatting_escapes_html_and_includes_links(self):
        post = format_repo_post(
            name="<Tool>",
            section="Web & Cloud",
            source_url="https://github.com/o/r",
            archive_url="https://archive.org/details/acr-o-r",
            filename="o-r-abc1234.zip.enc",
            size=2048,
            sha="abc1234def",
            password_hint="see repo docs",
            parts=2,
        )
        self.assertIn("&lt;Tool&gt;", post)
        self.assertIn("Web &amp; Cloud", post)
        self.assertIn("https://archive.org/details/acr-o-r", post)
        self.assertIn("cat o-r-abc1234.zip.enc.part-* &gt; o-r-abc1234.zip.enc", post)
        self.assertNotIn("archive.org", format_repo_post("T", "S", "https://github.com/o/r", "", "f.zip.enc", 1, "abc", "h", 1))
        web = format_web_post("Site", "OSINT", "https://example.org/?a=1&b=2", "https://web.archive.org/web/1/x")
        self.assertIn("https://example.org/?a=1&amp;b=2", web)
        self.assertIn("https://web.archive.org/web/1/x", web)

    def test_document_caption_is_plain_text_escaped_and_bounded(self):
        self.file.write_bytes(b"z")
        self.server.on("POST", f"/bot{TOKEN}/sendDocument", ok(1), ok(2))
        self.client.send_document(self.file, "A & <B>")
        self.assertIn(b"A &amp; &lt;B&gt;", self.server.calls("POST")[0].body)
        self.client.send_document(self.file, "&" * 2000)
        body = self.server.calls("POST")[1].body.decode()
        caption = body.split('name="caption"\r\n\r\n', 1)[1].split("\r\n", 1)[0]
        self.assertLessEqual(len(caption), 1024)
        self.assertTrue(caption.endswith("&amp;"))

    def test_long_html_splits_on_line_boundaries(self):
        self.server.on("POST", f"/bot{TOKEN}/sendMessage", ok(1), ok(2))
        line = "<b>" + "x" * 90 + "</b> &amp;"
        self.client.send_text("\n".join([line] * 50))
        texts = [parse_qs(c.body.decode())["text"][0] for c in self.server.calls("POST")]
        self.assertEqual(len(texts), 2)
        for text in texts:
            self.assertLessEqual(len(text), 4096)
            self.assertTrue(all(part == line for part in text.split("\n")))

    def test_message_links(self):
        self.assertEqual(message_link("@acr_backup", 7), "https://t.me/acr_backup/7")
        self.assertEqual(message_link("-1001234567890", 7), "https://t.me/c/1234567890/7")
        self.assertIsNone(message_link("12345", 7))


if __name__ == "__main__":
    unittest.main()
