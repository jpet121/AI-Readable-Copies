"""Real Windows reader/rename contention at the actual checkpoint seams."""

from pathlib import Path
from unittest.mock import patch
import unittest, tempfile, threading, os, sys, json, time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies import store, chunks


@unittest.skipUnless(os.name == "nt", "Windows sharing semantics")
class CheckpointSharing(unittest.TestCase):
    def test_brief_reader_releases_then_atomic_checkpoint_succeeds(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.json"
            store.atomic(path, {"value": "old"})
            reader = path.open("rb")
            release = threading.Timer(0.025, reader.close)
            release.start()
            try:
                store.atomic(path, {"value": "new"})
            finally:
                release.join()
                reader.close()
            self.assertEqual(store.read(path), {"value": "new"})
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_persistent_reader_fails_boundedly_and_old_checkpoint_survives(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "checkpoint.json"
            store.atomic(path, {"value": "old"})
            with path.open("rb"):
                started = time.monotonic()
                with self.assertRaises(PermissionError):
                    store.atomic(path, {"value": "new"})
                self.assertLess(time.monotonic() - started, 0.8)
                self.assertEqual(store.read(path), {"value": "old"})
            self.assertEqual(list(path.parent.glob("*.tmp")), [])

    def test_actual_chunk_progress_survives_brief_reader_and_reconstructs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "blocks.jsonl"
            text = "Located Unicode 漢字 text.\n" * 400
            source.write_text(
                json.dumps({"id": "page1", "locator": "Page1", "text": text}) + "\n",
                encoding="utf-8",
            )
            summary = self.chunk_with_brief_reader(root, source)
            actual = []
            for line in (
                (root / "chunks.jsonl").read_text(encoding="utf-8").splitlines()
            ):
                entry = json.loads(line)
                actual.append(
                    (root / entry["path"]).read_text(encoding="utf-8")[
                        entry["header_chars"] :
                    ]
                )
            self.assertEqual("".join(actual), text)
            self.assertEqual(summary["chunk_count"], len(actual))

    def chunk_with_brief_reader(self, root, source):
        real_replace = os.replace
        triggered = False
        timers = []
        readers = []

        def held_once(src, dst):
            nonlocal triggered
            if (
                Path(dst).name == "chunks-progress.json"
                and Path(dst).exists()
                and not triggered
            ):
                triggered = True
                reader = Path(dst).open("rb")
                readers.append(reader)
                timer = threading.Timer(0.025, reader.close)
                timers.append(timer)
                timer.start()
            return real_replace(src, dst)

        try:
            with patch.object(chunks.os, "replace", side_effect=held_once):
                summary = chunks.make_chunks(source, root / "chunks", 200)
        finally:
            for timer in timers:
                timer.join()
            for reader in readers:
                reader.close()
        self.assertTrue(triggered)
        return summary
