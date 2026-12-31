"""Exercise real publication and metadata with synthetic engine results."""
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import human_folders as h
import clean_batch
import human_export
from copies import store


def export(root, activity, entry, stage, label, name):
    stage.mkdir(parents=True)
    (stage / "part.md").write_text("text")
    record = dict(label=label, input_name=name, engine_status="ready", historical=False,
                  engine_profile="test", source_sha256=h.digest_file(root / "Input" / name),
                  parts=[dict(path="part.md")], files=human_export.files(stage))
    h.atomic(stage / "Details/export.json", record)
    return record


class Batch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        h.dirs(self.root)
        self.out = self.root / "Output"
        self.summary = self.out / "Conversion Summary.md"
        self.enterContext(patch.object(h.core, "profile", return_value="test"))
        self.enterContext(patch.object(h.core, "batch_first_pass", return_value={}))
        self.enterContext(patch.object(h, "prepare_copy", return_value={}))
        self.enterContext(patch.object(h, "export_book", export))

    def add(self, name, data="input"):
        (self.root / "Input" / name).write_text(data)

    def convert(self):
        with redirect_stdout(StringIO()):
            return h.process_inputs(self.root)

    def test_interruption(self):
        self.add("A.docx")
        self.assertEqual(self.convert(), 0)
        self.add("A.docx", "changed")
        self.add("B.docx")
        rename = Path.rename

        def interrupt(path, dest):
            if path.name == "book" and dest.name == "A":
                raise OSError("simulated rename failure")
            return rename(path, dest)

        with patch.object(Path, "rename", interrupt), self.assertRaisesRegex(OSError, "simulated"):
            self.convert()
        pending = h.state(self.root)["pending"]
        self.assertEqual(pending["record"]["label"], "A")
        self.assertFalse((self.out / "B").exists())
        with self.assertRaises(h.NonReady):
            h.publish(self.root, h.state(self.root), self.root / "other", {"label": "B"})
        for name in ("Input", "Output"):
            (self.root / name).rename(self.root / ("held" + name))
        with self.assertRaisesRegex(h.NonReady, "publication"):
            clean_batch.check(self.root)
        for name in ("Input", "Output"):
            (self.root / ("held" + name)).rename(self.root / name)
        self.assertEqual(self.convert(), 0)
        self.assertTrue(all((self.out / n / "part.md").exists() for n in "AB"))
        self.assertIsNone(h.state(self.root)["pending"])

    def test_abrupt_exit(self):
        self.add("A.docx")
        self.add("B.docx")
        original = Path.rename

        def stop(path, dest):
            if path.name == "book":
                raise SystemExit("stop")
            return original(path, dest)

        with patch.object(Path, "rename", stop):
            with self.assertRaises(SystemExit):
                self.convert()
        ledger = h.state(self.root)
        self.assertEqual(ledger["pending"]["record"]["label"], "A")
        self.assertEqual(set(ledger["consents"]), {"A.docx", "B.docx"})
        self.assertEqual(self.convert(), 0)
        self.assertEqual(len(h.state(self.root)["books"]), 2)

    def check_link(self, name):
        self.assertEqual(self.convert(), 0)
        label = h.state(self.root)["books"][name]["label"]
        self.assertNotEqual(label.casefold(), self.summary.name.casefold())
        self.assertIn(quote(label + "/part.md"), self.summary.read_text())
        self.assertTrue((self.out / label / "part.md").is_file())

    def test_collision(self):
        name = "Conversion Summary.md.pdf"
        self.add(name)
        self.check_link(name)
        self.check_link(name)

    def test_legacy(self):
        name = "CONVERSION SUMMARY.MD.pdf"
        self.add(name)
        label = name[:-4]
        folder = self.out / label
        saved = h.state(self.root)
        saved["books"][name] = export(self.root, None, None, folder, label, name)
        h.save(self.root, saved)
        (folder / "part.md").write_text("manual")
        with self.assertRaisesRegex(h.NonReady, "Move"):
            self.convert()
        folder.rename(self.root / "held")
        self.check_link(name)
        self.assertEqual((self.root / "held/part.md").read_text(), "manual")

    def test_control(self):
        self.add("same.docx")
        self.add("same.xlsx")
        self.assertEqual(self.convert(), 0)
        self.summary.write_text("manual")
        self.assertEqual(self.convert(), 0)
        state = h.state(self.root)
        self.assertEqual(len({r["label"] for r in state["books"].values()}), 2)
        self.assertEqual((self.root / state["summary_history"][-1]).read_text(), "manual")

    def measure(self, count):
        for i in range(count):
            self.add(f"{i:04}.docx")
        sizes = [0, 0]
        original = Path.write_text

        def write(path, text, *args, **kwargs):
            if path.parent.name == "human":
                sizes[0] += text.count("| Converted |")
            return original(path, text, *args, **kwargs)

        def record(path, value):
            sizes[1] += len(store.canonical(value).encode())
            store.atomic(path, value)

        with patch.object(Path, "write_text", write), patch.object(h, "atomic", record):
            self.assertEqual(self.convert(), 0)
        self.assertEqual(len(h.state(self.root)["books"]), count)
        print("documents, rows, metadata bytes:", count, *sizes, flush=True)
        return sizes

    def test_scale(self):
        first = self.measure(100)
        self.root = self.root / "next"
        h.dirs(self.root)
        second = self.measure(200)
        self.assertEqual([first[0], second[0]], [100, 200])
        self.assertLessEqual(second[1], first[1] * 2.2)

    def test_consent_and_compaction(self):
        self.add("source.docx")
        path = self.root / "Input/source.docx"
        saved = h.state(self.root)
        saved.incremental = True
        approval = h.size_consent(path, 1, ask=lambda prompt: "YES")
        saved["consents"][path.name] = approval
        h.persist(self.root, saved, consents={path.name: approval})
        restored = h.state(self.root)
        self.assertEqual(restored["consents"][path.name], approval)
        restored.incremental = True
        path.unlink()
        h.reconcile(self.root, restored)
        current = h.state(self.root)
        self.assertFalse(current["consents"])
        with patch.object(Path, "unlink", side_effect=OSError("interrupted pruning")):
            with self.assertRaises(OSError):
                h.save(self.root, current)
        replay = h.state(self.root)
        self.assertEqual(len(replay["consent_history"]), 1)
        self.assertFalse(replay["consents"])
        h.save(self.root, replay)
        self.assertFalse(list(h.entries(self.root)))
