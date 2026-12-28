"""Exercise the public CI output boundary with synthetic child processes."""

import subprocess
import sys
import unittest
from pathlib import Path


class CheckTest(unittest.TestCase):
    def run_check(self, script):
        return subprocess.run(
            [
                sys.executable,
                "-IB",
                str(Path(__file__).with_name("ci_check.py")),
                sys.executable,
                "-IB",
                "-c",
                script,
            ],
            capture_output=True,
            check=False,
            text=True,
        )

    def test_failure_preserves_status_without_forwarding_child_output(self):
        result = self.run_check("""
import sys
print("CI_STAGE first-turn", flush=True)
print("CI_STAGE private-value")
print("::warning::private-value")
print("HttpTimeoutException: private-value", file=sys.stderr)
sys.exit(17)
""")
        self.assertEqual(result.returncode, 17)
        self.assertIn(
            "::error::Java validation | first-turn | HTTP timeout | exit 17",
            result.stdout,
        )
        self.assertNotIn("private-value", result.stdout + result.stderr)

    def test_failure_does_not_reuse_previous_stage_error(self):
        result = self.run_check(
            'print("AssertionError"); print("CI_STAGE resume"); exit(1)'
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("resume | command failed", result.stdout)

    def test_success_only_reports_known_stages(self):
        result = self.run_check('print("CI_STAGE contracts"); print("private-value")')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "Java validation | contracts\n")
        self.assertFalse(result.stderr)


if __name__ == "__main__":
    unittest.main()
