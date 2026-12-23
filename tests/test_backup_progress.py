import io
import time
import unittest

from backup.packager import _track_git_line
from backup.progress import REFRESH_SECONDS, Progress, Step, TrackedReader


class ProgressTest(unittest.TestCase):
    def test_renders_bytes_bar(self):
        step = Step("Zipping", 2048)
        step.advance(1024)
        line = step.render(200)
        self.assertIn("[############------------]  50%", line)
        self.assertIn("1.0 KB / 2.0 KB", line)

    def test_render_fits_terminal_width(self):
        self.assertEqual(len(Step("Uploading to archive.org", 10).render(20)), 19)

    def test_enabled_progress_draws_and_clears(self):
        stream = io.StringIO()
        with Progress(stream, enabled=True).step("Encrypting"):
            time.sleep(REFRESH_SECONDS * 3)
        self.assertIn("Encrypting", stream.getvalue())
        self.assertTrue(stream.getvalue().endswith("\r\x1b[2K"))

    def test_non_terminal_stream_stays_silent(self):
        stream = io.StringIO()
        with Progress(stream).step("Encrypting"):
            time.sleep(REFRESH_SECONDS * 2)
        self.assertEqual(stream.getvalue(), "")

    def test_reader_tracks_bytes(self):
        step = Step("Uploading", 5)
        reader = TrackedReader(io.BytesIO(b"hello"), step, "waiting for server")
        self.assertEqual(reader.read(3) + reader.read(3) + reader.read(3), b"hello")
        self.assertEqual((step.done, step.detail), (5, "waiting for server"))

    def test_parses_git_progress(self):
        step = Step("Cloning")
        self.assertTrue(_track_git_line("Receiving objects:  45% (9/20), 12.00 MiB | 3.10 MiB/s", step))
        self.assertEqual((step.fraction, step.detail), (0.45, "receiving objects 12.00 MiB | 3.10 MiB/s"))
        self.assertFalse(_track_git_line("fatal: repository not found", step))


if __name__ == "__main__":
    unittest.main()
