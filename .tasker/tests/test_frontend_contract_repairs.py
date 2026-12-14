"""Check consent reconciliation and reused display outcome contracts."""
from pathlib import Path
import contextlib
import hashlib
import io
import importlib.util
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "scripts"), str(PROJECT / "src")]
import human_folders as human
from copies.store import NonReady

CLI_SPEC = importlib.util.spec_from_file_location("frontend_copies_cli", PROJECT / "copies.py")
cli = importlib.util.module_from_spec(CLI_SPEC)
CLI_SPEC.loader.exec_module(cli)
GATE_SPEC = importlib.util.spec_from_file_location("frontend_ready_gate", PROJECT / "scripts/with_ready.py")
gate = importlib.util.module_from_spec(GATE_SPEC)
GATE_SPEC.loader.exec_module(gate)


class FrontendContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        human.dirs(self.root)
        self.source = self.root / "Input/Report.docx"
        self.source.write_bytes(b"Synthetic original")

    def test_direct_ready_gate_refuses_installation_before_preparing_or_launching(self):
        program = self.root / ".tasker"
        activity = program / "activities/synthetic"
        activity.mkdir(parents=True)
        (program / ".installing").write_text("Synthetic update marker", encoding="utf-8")
        arguments = ["with_ready.py", "--activity", "synthetic", "--", "synthetic-consumer"]
        with (
            patch.object(gate, "ROOT", program),
            patch.object(sys, "argv", arguments),
            patch.object(gate, "prepare", side_effect=AssertionError("Prepared during installation")) as prepared,
            patch.object(gate.subprocess, "run") as launched,
        ):
            with self.assertRaisesRegex(NonReady, "Update in progress"):
                gate.main()
        prepared.assert_not_called()
        launched.assert_not_called()

    def test_summary_observed_absence_revokes_approval_and_keeps_history(self):
        consent = human.size_consent(self.source, 1, ask=lambda _: "YES")
        saved = human.state(self.root)
        saved["consents"][self.source.name] = consent
        saved["books"][self.source.name] = {"label": "Report", "parts": [],
            "engine_status": "ready", "historical": True}
        human.save(self.root, saved)
        parked = self.root / "parked.docx"
        self.source.rename(parked)
        human.summary(self.root, saved)
        observed = human.state(self.root)
        self.assertNotIn(self.source.name, observed["consents"])
        self.assertEqual(observed["consent_history"][-1]["approval"], consent)
        self.assertIn("Input removed", (self.root / "Output/Conversion Summary.md").read_text())
        self.assertEqual(parked.read_bytes(), b"Synthetic original")

    def test_observed_absence_revokes_consent_before_empty_return(self):
        consent = human.size_consent(self.source, 1, ask=lambda _: "YES")
        state = human.state(self.root)
        state["consents"][self.source.name] = consent
        human.save(self.root, state)
        parked = self.root / "parked.docx"
        self.source.rename(parked)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(human.process_inputs(self.root), 0)
        observed = human.state(self.root)
        self.assertNotIn(self.source.name, observed["consents"])
        parked.rename(self.source)
        with self.assertRaises(NonReady):
            human.size_consent(self.source, 1, observed["consents"].get(self.source.name))
        self.assertEqual(self.source.read_bytes(), b"Synthetic original")

    def test_unchanged_approval_reuses_and_exact_threshold_needs_no_permission(self):
        consent = human.size_consent(self.source, 1, ask=lambda _: "YES")
        saved = human.state(self.root)
        saved["consents"][self.source.name] = consent
        human.save(self.root, saved)
        paths, problems = human.discover_inputs(self.root, saved)
        self.assertEqual(paths, [self.source])
        self.assertEqual(problems, [])
        self.assertEqual(saved["consents"][self.source.name], consent)
        self.assertEqual(human.size_consent(self.source, 1, consent), consent)
        self.assertFalse(human.size_consent(self.source, self.source.stat().st_size)["required"])

    def test_observed_directory_replacement_revokes_before_original_returns(self):
        saved = human.state(self.root)
        consent = human.size_consent(self.source, 1, ask=lambda _: "YES")
        saved["consents"][self.source.name] = consent
        human.save(self.root, saved)
        parked = self.root / "parked.docx"
        self.source.rename(parked)
        self.source.mkdir()
        with contextlib.redirect_stdout(io.StringIO()) as captured:
            self.assertEqual(human.process_inputs(self.root), 10)
        observed = human.state(self.root)
        self.assertIn("subfolder not processed", captured.getvalue())
        self.assertNotIn(self.source.name, observed["consents"])
        self.assertEqual(observed["consent_history"][-1]["approval"], consent)
        self.assertTrue(observed["consent_history"][-1]["reason"])
        self.source.rmdir()
        parked.rename(self.source)
        with self.assertRaises(NonReady):
            human.size_consent(self.source, 1, observed["consents"].get(self.source.name))
        self.assertEqual(self.source.read_bytes(), b"Synthetic original")

    def test_observed_regular_replacement_revokes_without_affecting_other_source(self):
        saved = human.state(self.root)
        consent = human.size_consent(self.source, 1, ask=lambda _: "YES")
        other = self.root / "Input/Other.pdf"
        other.write_bytes(b"Another synthetic original")
        other_consent = human.size_consent(other, 1, ask=lambda _: "YES")
        saved["consents"] = {self.source.name: consent, other.name: other_consent}
        human.save(self.root, saved)
        parked = self.root / "parked.docx"
        self.source.rename(parked)
        self.source.write_bytes(b"x")
        human.discover_inputs(self.root, saved)
        self.assertNotIn(self.source.name, saved["consents"])
        self.assertEqual(saved["consents"][other.name], other_consent)
        self.assertFalse(human.size_consent(self.source, 1)["required"])
        self.source.unlink()
        parked.rename(self.source)
        with self.assertRaises(NonReady):
            human.size_consent(self.source, 1, saved["consents"].get(self.source.name))
        self.assertEqual(self.source.read_bytes(), b"Synthetic original")
        self.assertEqual(other.read_bytes(), b"Another synthetic original")

    def test_observed_rejected_hardlink_revokes_approval_without_reading_content(self):
        saved = human.state(self.root)
        consent = human.size_consent(self.source, 1, ask=lambda _: "YES")
        saved["consents"][self.source.name] = consent
        human.save(self.root, saved)
        linked = self.root / "linked.docx"
        os.link(self.source, linked)
        with (
            patch.object(human.core, "fingerprint", side_effect=AssertionError("Rejected source must not be read")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        observed = human.state(self.root)
        self.assertNotIn(self.source.name, observed["consents"])
        linked.unlink()
        with self.assertRaises(NonReady):
            human.size_consent(self.source, 1, observed["consents"].get(self.source.name))
        self.assertEqual(self.source.read_bytes(), b"Synthetic original")

    def test_reused_partial_requires_attention_and_ready_reuse_succeeds(self):
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        folder = self.root / "Output/Report"
        (folder / "Details").mkdir(parents=True)
        (folder / "Report.md").write_bytes(b"Synthetic extracted text")
        record = {
            "input_name": self.source.name, "label": "Report", "historical": False,
            "engine_profile": "synthetic", "source_sha256": digest,
            "parts": [{"path": "Report.md", "tokens": 5}],
            "files": {"Report.md": hashlib.sha256((folder / "Report.md").read_bytes()).hexdigest()},
        }
        (self.root / "activities/easy-button-library").mkdir(parents=True)
        for status, expected in (("partial", 10), ("ready", 0)):
            with self.subTest(status=status):
                record["engine_status"] = status
                human.atomic(folder / "Details/export.json", record)
                state = human.state(self.root)
                state["books"][self.source.name] = record
                human.save(self.root, state)
                fingerprint = {"sha256": digest, "stat": human.stamp(self.source), "bytes": self.source.stat().st_size}
                with (
                    patch.object(human.core, "config", return_value={"approval_threshold_bytes": 50_000_000_000}),
                    patch.object(human.core, "profile", return_value="synthetic"),
                    patch.object(human.core, "fingerprint", return_value=fingerprint),
                    patch.object(human, "prepare_visible", side_effect=AssertionError("Reused output must not reconvert")),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(human.process_inputs(self.root), expected)
                self.assertEqual((folder / "Report.md").read_bytes(), b"Synthetic extracted text")

    def test_cli_installation_guard_blocks_dispatch_and_commit_restores_it(self):
        program = self.root / ".tasker"
        program.mkdir()
        marker = program / ".installing"
        marker.write_text("Synthetic incomplete installation", encoding="utf-8")
        with (
            patch.object(cli, "ROOT", program),
            patch.object(sys, "argv", ["copies.py", "init", "--name", "synthetic"]),
            patch.object(cli, "init_activity", return_value={"activity": "synthetic"}) as initialize,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaisesRegex(NonReady, "Update in progress; preserve files and resume the saved installation"):
                cli.main()
            initialize.assert_not_called()
            marker.unlink()
            self.assertEqual(cli.main(), 0)
            initialize.assert_called_once_with(program, "synthetic", None)

    def test_human_installation_guard_blocks_processing_and_commit_restores_it(self):
        program = self.root / ".tasker"
        program.mkdir()
        marker = program / ".installing"
        marker.write_text("Synthetic incomplete installation", encoding="utf-8")
        capture = io.StringIO()
        with (
            patch.object(human, "PROGRAM_ROOT", program),
            patch.object(human, "ROOT", self.root),
            patch.object(sys, "argv", ["human_folders.py"]),
            patch.object(human, "process_inputs", return_value=0) as processing,
            contextlib.redirect_stdout(capture),
        ):
            self.assertEqual(human.main(), 10)
            processing.assert_not_called()
            self.assertIn("Update in progress; preserve files and resume the saved installation.", capture.getvalue())
            marker.unlink()
            self.assertEqual(human.main(), 0)
            processing.assert_called_once_with(self.root, interactive=False)
