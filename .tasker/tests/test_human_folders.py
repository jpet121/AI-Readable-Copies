"""Human-folder lifecycle checks on synthetic files in isolated temporary roots."""

from pathlib import Path
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "scripts"))

import human_folders as human
from copies.store import NonReady, stamp


class HumanFolders(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        human.dirs(self.root)
        self.workspace = self.root
        self.counter = 0

    def stage_record(
        self,
        *,
        label="Synthetic Book",
        input_name="Synthetic Book.pdf",
        body="Synthetic text\n",
        sha=None,
    ):
        self.counter += 1
        stage = (
            self.workspace / ".runtime" / "human" / "staging" / str(self.counter) / "book"
        )
        (stage / "Details").mkdir(parents=True)
        filename = label + ".md"
        (stage / filename).write_text(body, encoding="utf-8", newline="")
        record = {
            "schema": 1,
            "label": label,
            "input_name": input_name,
            "source_sha256": sha or hashlib.sha256(body.encode()).hexdigest(),
            "historical": False,
            "engine_status": "ready",
            "engine_profile": "synthetic",
            "parts": [{"path": filename, "tokens": 12}],
            "files": {
                filename: hashlib.sha256((stage / filename).read_bytes()).hexdigest()
            },
        }
        human.atomic(stage / "Details" / "export.json", record)
        return stage, record

    def test_size_consent_never_opens_source_and_reuses_only_same_stat(self):
        source = self.root / "Input" / "Large.pdf"
        source.write_bytes(b"synthetic")
        with patch.object(
            Path, "open", side_effect=AssertionError("Content opened before consent")
        ):
            with self.assertRaises(NonReady):
                human.size_consent(source, 1)
            with self.assertRaises(NonReady):
                human.size_consent(source, 1, ask=lambda prompt: "NO")
            approved = human.size_consent(source, 1, ask=lambda prompt: "YES")
            self.assertTrue(approved["approved"])
            reused = human.size_consent(
                source,
                1,
                previous=approved,
                ask=lambda prompt: self.fail(
                    "Unchanged consent unexpectedly asked again"
                ),
            )
            self.assertEqual(reused, approved)
            self.assertFalse(human.size_consent(source, len(b"synthetic"))["required"])
        source.write_bytes(b"different-size synthetic")
        with self.assertRaises(NonReady):
            human.size_consent(source, 1, previous=approved)

    def test_input_change_while_asking_cancels_size_consent(self):
        source = self.root / "Input" / "Large.pdf"
        source.write_bytes(b"synthetic")

        def change_during_prompt(prompt):
            self.assertIn(source.name, prompt)
            source.write_bytes(b"changed synthetic version")
            return "YES"

        with self.assertRaisesRegex(NonReady, "changed"):
            human.size_consent(source, 1, ask=change_during_prompt)

    def test_process_requires_size_consent_before_fingerprint_or_import(self):
        (self.root / "Input" / "Synthetic.pdf").write_bytes(b"synthetic")
        with (
            patch.object(
                human, "size_consent", side_effect=NonReady("Permission required")
            ),
            patch.object(
                human.core,
                "fingerprint",
                side_effect=AssertionError("Hashed without consent"),
            ) as fingerprint,
            patch.object(
                human,
                "import_snapshot",
                side_effect=AssertionError("Imported without consent"),
            ) as imported,
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        fingerprint.assert_not_called()
        imported.assert_not_called()
        self.assertFalse((self.root / "activities" / "easy-button-library").exists())

    def test_observed_digest_change_revokes_prior_consent_even_when_stat_matches(self):
        source = self.root / "Input" / "Synthetic.pdf"
        source.write_bytes(b"Input version A\n")
        before = source.stat()
        prior = {
            "stat": stamp(source),
            "required": True,
            "approved": True,
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        }
        state = human.state(self.root)
        state["consents"][source.name] = prior
        human.save(self.root, state)
        source.write_bytes(b"Input version B\n")
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertEqual(stamp(source), prior["stat"])
        real_size_consent = human.size_consent

        def synthetic_threshold(path, threshold, previous=None, ask=None):
            self.assertIsInstance(threshold, int)
            return real_size_consent(path, 1, previous, ask)

        with (
            patch.object(human, "size_consent", side_effect=synthetic_threshold),
            patch.object(
                human,
                "import_snapshot",
                side_effect=AssertionError(
                    "Changed version imported using prior consent"
                ),
            ) as imported,
            patch.object(human.core, "approve") as approved,
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        imported.assert_not_called()
        approved.assert_not_called()

    def test_publication_is_idempotent_and_manual_output_additions_block_replacement(
        self,
    ):
        state = human.state(self.root)
        old_stage, old = self.stage_record(body="Old output\n")
        human.publish(self.root, state, old_stage, old)
        human.recover_publication(self.root, human.state(self.root))
        output = self.root / "Output" / old["label"]
        self.assertTrue(human.export_matches(self.root, output, old))
        (output / "My notes.txt").write_text("Owner notes", encoding="utf-8")
        new_stage, new = self.stage_record(body="New output\n")
        with self.assertRaisesRegex(NonReady, "edits or added files"):
            human.publish(self.root, state, new_stage, new)
        self.assertEqual(
            (output / old["parts"][0]["path"]).read_text(encoding="utf-8"),
            "Old output\n",
        )
        self.assertEqual(
            (output / "My notes.txt").read_text(encoding="utf-8"), "Owner notes"
        )
        self.assertTrue(new_stage.is_dir())
        self.assertFalse(list((self.root / "build" / "human-history").rglob("*.md")))
        output.rename(self.root / "Output" / "Owner preserved book")
        human.recover_publication(self.root, human.state(self.root))
        self.assertTrue(human.export_matches(self.root, output, new))

    def test_recovery_after_archiving_old_folder_preserves_both_generations(self):
        self.check_archive_recovery()

    def test_installed_archive_recovery(self):
        self.workspace = self.root / ".tasker"
        marker = self.workspace / "scripts" / "human_folders.py"
        marker.parent.mkdir(parents=True)
        marker.touch()
        human.dirs(self.root)
        self.check_archive_recovery()

    def check_archive_recovery(self):
        state = human.state(self.root)
        old_stage, old = self.stage_record(body="Old output\n")
        human.publish(self.root, state, old_stage, old)
        new_stage, new = self.stage_record(body="New output\n")
        real_rename = Path.rename

        def interrupt_before_new_move(path, target):
            if path == new_stage:
                raise OSError("Synthetic interruption after old archive")
            return real_rename(path, target)

        with patch.object(
            Path, "rename", autospec=True, side_effect=interrupt_before_new_move
        ):
            with self.assertRaises(OSError):
                human.publish(self.root, state, new_stage, new)
        persisted = human.state(self.root)
        self.assertIsNotNone(persisted["pending"])
        archive = self.workspace / persisted["pending"]["archive"]
        self.assertEqual(
            archive.parent, self.workspace / "build" / "human-history" / old["label"]
        )
        self.assertTrue(human.export_matches(self.root, archive, old))
        self.assertTrue(new_stage.is_dir())
        human.recover_publication(self.root, persisted)
        self.assertTrue(
            human.export_matches(self.root, self.root / "Output" / new["label"], new)
        )
        self.assertTrue(human.export_matches(self.root, archive, old))
        self.assertIsNone(human.state(self.root)["pending"])

    def test_recovery_after_new_folder_move_before_ledger_save(self):
        state = human.state(self.root)
        stage, record = self.stage_record()
        real_save = human.save
        calls = 0

        def interrupted_save(root, value):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("Synthetic interruption before final ledger save")
            return real_save(root, value)

        with patch.object(human, "save", side_effect=interrupted_save):
            with self.assertRaises(OSError):
                human.publish(self.root, state, stage, record)
        persisted = human.state(self.root)
        self.assertIsNotNone(persisted["pending"])
        human.recover_publication(self.root, persisted)
        self.assertEqual(human.state(self.root)["books"][record["input_name"]], record)
        self.assertIsNone(human.state(self.root)["pending"])

    def simulated_catalog(self, activity):
        source = next((activity / "originals").glob("*.pdf"))
        entry = {
            "path": source.name,
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "status": "ready",
            "bundle": "ai/synthetic-bundle",
            "profile": human.core.profile(human.core.config(activity)),
            "revision": 1,
        }
        return {"sources": {"synthetic": entry}}

    def simulated_export(
        self, root, activity, entry, stage, label, input_name
    ):
        self.assertEqual(Path(root), self.root)
        created, record = self.stage_record(
            label=label,
            input_name=input_name,
            body=(activity / "originals" / entry["path"]).read_text(encoding="utf-8"),
            sha=entry["sha256"],
        )
        record["engine_profile"] = entry["profile"]
        human.atomic(created / "Details" / "export.json", record)
        stage.parent.mkdir(parents=True, exist_ok=True)
        created.rename(stage)
        return record

    def test_changed_input_preserves_snapshot_and_output_in_separate_activity(self):
        source = self.root / "Input" / "Synthetic Book.pdf"
        source.write_bytes(b"Synthetic original version one\n")
        historical = self.root / "activities" / "real-file-pilot" / "originals"
        historical.mkdir(parents=True)
        sentinel = historical / "Preserve.pdf"
        sentinel.write_bytes(b"Historical sentinel")
        with (
            patch.object(
                human, "prepare_visible", return_value=({"ready": True}, 0)
            ) as prepare,
            patch.object(human, "units", return_value=0),
            patch.object(human, "load_catalog", side_effect=self.simulated_catalog),
            patch.object(human, "export_book", side_effect=self.simulated_export),
        ):
            self.assertEqual(human.process_inputs(self.root), 0)
            self.assertEqual(human.process_inputs(self.root), 0)
            self.assertEqual(
                prepare.call_count,
                1,
                "Unchanged Input should not prepare historical or existing exports again",
            )
            source.write_bytes(b"Synthetic original version two, changed\n")
            self.assertEqual(human.process_inputs(self.root), 0)
        self.check_preserved_versions(source, sentinel, prepare)

    def check_preserved_versions(self, source, sentinel, prepare):
        activity = self.root / "activities" / "easy-button-library"
        self.assertEqual(prepare.call_count, 2)
        self.assertEqual(
            (activity / "originals" / "Synthetic Book.pdf").read_bytes(),
            source.read_bytes(),
        )
        history = [
            path
            for path in (activity / ".runtime" / "input-history").rglob("*.pdf")
            if path.is_file()
        ]
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].read_bytes(), b"Synthetic original version one\n")
        archives = list(
            (self.root / "build" / "human-history").rglob("Synthetic Book.md")
        )
        self.assertEqual(len(archives), 1)
        self.assertEqual(
            archives[0].read_text(encoding="utf-8"), "Synthetic original version one\n"
        )
        self.assertEqual(sentinel.read_bytes(), b"Historical sentinel")
        self.assertTrue(
            all(call.args[0] == activity for call in prepare.call_args_list)
        )

    def test_mixed_formats_keep_extensions_labels_versions_and_repeat_reuse(self):
        for name in ("Example.PDF", "Example.DOCX", "Example.XLSX", "Example.PPTX"):
            (self.root / "Input" / name).write_text(
                "Synthetic " + name + " version one\n", encoding="utf-8"
            )

        with (
            patch.object(
                human, "prepare_visible", return_value=({"ready": True}, 0)
            ) as prepared,
            patch.object(human, "units", return_value=0),
            patch.object(human, "load_catalog", side_effect=self.mixed_catalog),
            patch.object(human, "export_book", side_effect=self.simulated_export),
        ):
            self.assertEqual(human.process_inputs(self.root), 0)
            saved = human.state(self.root)["books"]
            self.assertEqual(len({r["label"].casefold() for r in saved.values()}), 4)
            self.assertEqual(
                {Path(call.args[1]).suffix for call in prepared.call_args_list},
                human.SUPPORTED_EXTENSIONS,
            )
            self.assertEqual(human.process_inputs(self.root), 0)
            self.assertEqual(prepared.call_count, 4)
            changed = self.root / "Input/Example.DOCX"
            changed.write_text("Synthetic DOCX version two\n", encoding="utf-8")
            self.assertEqual(human.process_inputs(self.root), 0)
            self.assertEqual(prepared.call_count, 5)
        activity = self.root / "activities/easy-button-library"
        history = [
            p
            for p in (activity / ".runtime/input-history").rglob("*.docx")
            if p.is_file()
        ]
        self.assertEqual(len(history), 1)
        self.assertEqual(
            history[0].read_text(encoding="utf-8"),
            "Synthetic Example.DOCX version one\n",
        )

    def mixed_catalog(self, activity):
        return {
            "sources": {
                p.name: {
                    "path": p.name,
                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                    "status": "ready",
                    "bundle": "ai/synthetic-bundle",
                    "profile": human.core.profile(human.core.config(activity)),
                    "revision": 1,
                }
                for p in (activity / "originals").iterdir()
            }
        }

    def test_unsupported_subfolders_and_office_locks_do_not_read_contents(self):
        (self.root / "Input/Old.doc").write_bytes(b"untouched")
        (self.root / "Input/Macro.xlsm").write_bytes(b"untouched")
        (self.root / "Input/Notes.txt").write_bytes(b"untouched")
        (self.root / "Input/~$Open.docx").write_bytes(b"lock contents")
        (self.root / "Input/Nested").mkdir()
        with patch.object(
            human.core,
            "fingerprint",
            side_effect=AssertionError("Unsupported/lock content read"),
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        text = (self.root / "Output/Conversion Summary.md").read_text(encoding="utf-8")
        for name in ("Old.doc", "Macro.xlsm", "Notes.txt", "Nested"):
            self.assertIn(name, text)
        self.assertNotIn("~$Open.docx", text)
        self.assertFalse((self.root / "activities/easy-button-library").exists())

    def test_new_partial_export_is_labeled_converted_with_notes(self):
        stage, record = self.stage_record(input_name="Report.docx")
        record["engine_status"] = "partial"
        s = human.state(self.root)
        s["books"]["Report.docx"] = record
        (self.root / "Input/Report.docx").write_bytes(b"synthetic")
        human.summary(
            self.root,
            s,
            ["Report.docx: converted with notes; see Conversion Notes.md."],
        )
        table = (
            (self.root / "Output/Conversion Summary.md")
            .read_text(encoding="utf-8")
            .split("## Needs attention")[0]
        )
        self.assertIn("Converted with notes", table)
        self.assertNotIn("Previous output retained", table)

    def test_native_size_approval_rejects_snapshot_digest_mismatch(self):
        source = self.root / "Input" / "Synthetic.pdf"
        source.write_bytes(b"Synthetic source\n")
        consent = {"stat": stamp(source), "required": True, "approved": True}
        event = {
            "approval_required": True,
            "source": "Synthetic.pdf",
            "bytes": source.stat().st_size,
            "confirmation_token": "synthetic-token",
        }
        with (
            patch.object(human, "size_consent", return_value=consent),
            patch.object(human, "units", return_value=0),
            patch.object(
                human, "prepare_visible", return_value=({"events": [event]}, 10)
            ),
            patch.object(
                human.core, "approve", return_value={"source_sha256": "wrong digest"}
            ) as approved,
            patch.object(human.core, "revoke_if_changed") as revoked,
            patch.object(human, "export_book") as exported,
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        approved.assert_called_once_with(
            self.root / "activities" / "easy-button-library", "synthetic-token"
        )
        revoked.assert_called_once()
        exported.assert_not_called()

    def test_native_size_approval_continues_only_for_same_consented_snapshot(self):
        source = self.root / "Input" / "Synthetic.pdf"
        source.write_bytes(b"Synthetic source\n")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        consent = {"stat": stamp(source), "required": True, "approved": True}
        event = {
            "approval_required": True,
            "source": "Synthetic.pdf",
            "bytes": source.stat().st_size,
            "confirmation_token": "synthetic-token",
        }
        with (
            patch.object(human, "size_consent", return_value=consent),
            patch.object(human, "units", return_value=0),
            patch.object(
                human,
                "prepare_visible",
                side_effect=[({"events": [event]}, 10), ({"ready": True}, 0)],
            ) as prepared,
            patch.object(
                human.core, "approve", return_value={"source_sha256": digest}
            ) as approved,
            patch.object(human, "load_catalog", side_effect=self.simulated_catalog),
            patch.object(human, "export_book", side_effect=self.simulated_export),
        ):
            self.assertEqual(human.process_inputs(self.root), 0)
        approved.assert_called_once()
        self.assertEqual(prepared.call_count, 2)

    def test_input_change_during_export_preserves_stage_without_publishing(self):
        source = self.root / "Input" / "Synthetic.pdf"
        source.write_bytes(b"Input version one\n")

        def export_while_input_changes(*args, **kwargs):
            record = self.simulated_export(*args, **kwargs)
            source.write_bytes(b"Input version two changed during export\n")
            return record

        with (
            patch.object(human, "prepare_visible", return_value=({"ready": True}, 0)),
            patch.object(human, "units", return_value=0),
            patch.object(human, "load_catalog", side_effect=self.simulated_catalog),
            patch.object(human, "export_book", side_effect=export_while_input_changes),
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        self.assertFalse((self.root / "Output" / "Synthetic").exists())
        self.assertEqual(human.state(self.root)["books"], {})
        self.assertTrue(
            list((self.root / ".runtime" / "human" / "staging").rglob("export.json"))
        )

    def test_incremental_progress_still_stops_at_finite_prepare_pass_limit(self):
        source = self.root / "Input" / "Synthetic.pdf"
        source.write_bytes(b"Synthetic source\n")
        calls = 0

        def increasing_units(*args):
            nonlocal calls
            self.assertEqual(args, (self.root / "activities/easy-button-library", "Synthetic.pdf"))
            calls += 1
            return calls

        pending = {"path": "Synthetic.pdf", "status": "pending"}
        with (
            patch.object(
                human, "prepare_visible", return_value=({"ready": False}, 10)
            ) as prepared,
            patch.object(human, "units", side_effect=increasing_units),
            patch.object(
                human, "load_catalog", return_value={"sources": {"synthetic": pending}}
            ),
            patch.object(human, "export_book") as exported,
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        self.assertEqual(prepared.call_count, human.MAX_PREPARE_PASSES)
        exported.assert_not_called()

    def test_disabled_preparation_does_not_export_existing_partial_as_new_work(self):
        (self.root / "Input" / "Synthetic.pdf").write_bytes(b"Synthetic source\n")

        def partial_catalog(activity):
            result = self.simulated_catalog(activity)
            result["sources"]["synthetic"]["status"] = "partial"
            return result

        with (
            patch.object(
                human,
                "prepare_visible",
                return_value=(
                    {"ready": False, "status": "disabled", "sources": []},
                    10,
                ),
            ),
            patch.object(human, "units", return_value=0),
            patch.object(human, "load_catalog", side_effect=partial_catalog),
            patch.object(
                human, "export_book", side_effect=self.simulated_export
            ) as exported,
        ):
            self.assertEqual(human.process_inputs(self.root), 10)
        exported.assert_not_called()

    def test_summary_refuses_hardlink_without_changing_linked_original(self):
        original = self.root / "Original.txt"
        original.write_bytes(b"Authoritative original remains unchanged")
        summary = self.root / "Output" / "Conversion Summary.md"
        os.link(original, summary)
        with self.assertRaises(NonReady):
            human.summary(self.root, human.state(self.root))
        self.assertEqual(
            original.read_bytes(), b"Authoritative original remains unchanged"
        )

    def test_owner_edited_summary_is_preserved_when_regenerated(self):
        current = self.root / "Output" / "Conversion Summary.md"
        state = human.state(self.root)
        human.summary(self.root, state)
        original_note = "Unique owner summary note: preserve me."
        current.write_text(
            current.read_text(encoding="utf-8") + "\n" + original_note, encoding="utf-8"
        )
        human.summary(self.root, state)
        candidates = [current, *(self.root / "build" / "human-history").rglob("*.md")]
        self.assertTrue(
            any(
                original_note in item.read_text(encoding="utf-8")
                for item in candidates
                if item.is_file()
            ),
            "Regeneration discarded an owner edit in Output/Conversion Summary.md",
        )

    def test_advisory_lock_excludes_second_run_and_releases_on_process_exit(self):
        code = (
            "import sys,time; from pathlib import Path; "
            f"sys.path.insert(0,{str(PROJECT / 'scripts')!r}); "
            "import human_folders as h; "
            "root=Path(sys.argv[1]); "
            'ctx=h.run_lock(root);ctx.__enter__();print("locked",flush=True);time.sleep(30)'
        )
        options = (
            {"creationflags": subprocess.CREATE_NO_WINDOW}
            if sys.platform == "win32"
            else {}
        )
        child = subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(self.root)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            **options,
        )
        try:
            self.assertEqual(child.stdout.readline().strip(), "locked")
            with self.assertRaises(NonReady):
                with human.run_lock(self.root):
                    self.fail("Overlapping facade run acquired the lock")
        finally:
            child.terminate()
            child.communicate(timeout=5)
        with human.run_lock(self.root):
            pass


if __name__ == "__main__":
    unittest.main()
