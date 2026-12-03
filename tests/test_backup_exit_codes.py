import unittest

from backup.runner import EXIT_DEFERRED, EXIT_ERROR, EXIT_OK, Report, exit_code


class ExitCodeTest(unittest.TestCase):
    def test_codes(self):
        cases = [
            (Report(), EXIT_OK),
            (Report(planned=["a"], processed=1, progressed=1, failed=1), EXIT_OK),
            (Report(planned=["a", "b"], processed=2, failed=1, deferred=1), EXIT_ERROR),
            (Report(planned=["a"], processed=1, failed=1), EXIT_ERROR),
            (Report(planned=["a"], processed=1, deferred=1), EXIT_DEFERRED),
            (Report(blocked=True), EXIT_DEFERRED),
            (Report(planned=["a"], processed=1, progressed=1, blocked=True), EXIT_OK),
        ]
        for report, expected in cases:
            with self.subTest(report=report):
                self.assertEqual(exit_code(report), expected)


if __name__ == "__main__":
    unittest.main()
