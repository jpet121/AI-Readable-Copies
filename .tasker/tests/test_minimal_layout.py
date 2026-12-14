"""Exercise public Input/Output with actual program files beneath a hidden internal root."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[1]


class MinimalLayout(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.program = self.root / ".tasker"
        self.program.mkdir()
        for name in ("src", "scripts"):
            shutil.copytree(
                PROJECT / name,
                self.program / name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        shutil.copy2(PROJECT / "copies.py", self.program / "copies.py")
        (self.root / "Input").mkdir()
        (self.root / "Output").mkdir()

    def call(self, script, *arguments):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                "-X",
                "utf8",
                str(self.program / script),
                *arguments,
            ],
            cwd=self.root.parent,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_empty_input_creates_public_summary_and_keeps_internal_storage_hidden(self):
        result = self.call("scripts/human_folders.py")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.root / "Output/Conversion Summary.md").is_file())
        self.assertTrue((self.program / ".runtime/human/state.json").is_file())
        self.assertFalse((self.program / "Input").exists())
        self.assertEqual(
            {p.name for p in self.root.iterdir()}, {"Input", "Output", ".tasker"}
        )

    def test_unsupported_outer_input_is_named_and_preserved(self):
        source = self.root / "Input/Older report.doc"
        source.write_bytes(
            b"Synthetic unsupported source; leave these bytes unchanged."
        )
        before = source.read_bytes()
        result = self.call("scripts/human_folders.py")
        self.assertEqual(result.returncode, 10, result.stdout + result.stderr)
        summary = (self.root / "Output/Conversion Summary.md").read_text(
            encoding="utf-8"
        )
        self.assertIn(source.name + ": unsupported format", summary)
        self.assertEqual(source.read_bytes(), before)
        self.assertFalse((self.root / ".runtime").exists())

    def test_outer_large_source_requests_permission_before_managed_import(self):
        initial = self.call(
            "copies.py",
            "init",
            "--name",
            "easy-button-library",
            "--approval-threshold",
            "1",
        )
        self.assertEqual(initial.returncode, 0, initial.stdout + initial.stderr)
        source = self.root / "Input/Large.docx"
        source.write_bytes(
            b"Synthetic oversized source; never parse or import without consent."
        )
        result = self.call("scripts/human_folders.py")
        self.assertEqual(result.returncode, 10, result.stdout + result.stderr)
        self.assertIn("permission threshold", result.stdout)
        activity = Path(json.loads(initial.stdout)["activity"])
        self.assertEqual(list((activity / "originals").iterdir()), [])
        self.assertFalse((self.program / "Output").exists())
