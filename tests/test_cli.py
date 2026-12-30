"""Refuse unsafe invocations before model loading."""

import io
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

from guihorizon.cli import main


class CliTests(unittest.TestCase):
    def test_early_errors(self):
        for cmd in (
            ["predict", "--model", "absent", "--image", "absent.png", "--instruction", "tap"],
            ["run", "--model", "absent", "--execute", "--task", "tap"],
            ["run", "--model", "absent", "--execute", "--dry-run", "--task", "tap"],
            ["run", "--model", "absent", "--max-steps", "0", "--task", "tap"],
        ):
            with (
                self.subTest(cmd=cmd),
                redirect_stderr(io.StringIO()),
                patch("sys.stdin", io.StringIO("EXECUTE\n")),
                self.assertRaises(SystemExit) as raised,
            ):
                main(cmd)
            self.assertEqual(raised.exception.code, 2)
