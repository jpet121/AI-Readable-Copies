from pathlib import Path
import unittest, sys, json, errno, zipfile, time
from unittest.mock import patch
from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).parent))
from test_controls import ControlFixture
from copies import core, store


class Repairs(ControlFixture):
    def test_contended_publication_and_approval_locks_obey_remaining_budget(self):
        a = self.activity()
        for name in ("publication.lock", "approval.lock"):
            with store.lock(a / ".runtime" / name):
                start = time.monotonic()
                with self.assertRaises(store.Deferred):
                    core.reconcile_one(a, "source.docx", "before-task", start + 0.15)
                self.assertLess(time.monotonic() - start, 0.8)
        c = store.read(a / "activity.json")
        c["before_task_seconds"] = 1
        store.atomic(a / "activity.json", c)
        with (
            store.lock(a / ".runtime/publication.lock"),
            patch.object(core, "verify_model_assets", return_value=None),
        ):
            start = time.monotonic()
            result, code = core.prepare(a)
            self.assertEqual(code, 10)
            self.assertFalse(result["ready"])
            self.assertEqual(result["status"], "deferred")
            self.assertLess(time.monotonic() - start, 1.8)

    def test_observed_small_replacement_revokes_large_approval_and_old_preview(self):
        a = self.activity(10)
        _, r = self.call("prepare", "--activity", str(a))
        token = next(
            e["confirmation_token"] for e in r["events"] if e.get("approval_required")
        )
        self.assertEqual(
            self.call("approve", "--activity", str(a), "--confirm", token)[0], 0
        )
        source = a / "originals/source.docx"
        old = a / ".runtime/approved-original.docx"
        source.rename(old)
        source.write_bytes(b"B")
        self.assertEqual(self.call("prepare", "--activity", str(a))[0], 10)
        source.unlink()
        old.rename(source)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 10)
        self.assertTrue(any(e.get("approval_required") for e in r["events"]))
        code, r = self.call("approve", "--activity", str(a), "--confirm", token)
        self.assertNotEqual(code, 0)
        self.assertIn("epoch", r["error"])

    def test_validation_expiry_is_pending_and_normal_retry_reuses_intact_bundle(self):
        a = self.activity()
        self.assertEqual(self.call("prepare", "--activity", str(a))[0], 0)
        before = next(iter(store.load_catalog(a)["sources"].values()))["bundle"]
        with patch.object(
            core,
            "bundle_ok",
            side_effect=store.Deferred(
                "Synthetic validation deadline expiry at the validator seam"
            ),
        ):
            r, code = core.prepare(a)
        self.assertEqual(code, 10)
        self.assertEqual(
            next(iter(store.load_catalog(a)["sources"].values()))["status"], "pending"
        )
        self.assertEqual(self.call("prepare", "--activity", str(a))[0], 0)
        self.assertEqual(
            next(iter(store.load_catalog(a)["sources"].values()))["bundle"], before
        )

    def test_transient_io_is_retried_once_then_actual_adapter_finishes(self):
        a = self.activity()
        original = core.worker
        count = 0

        def first_transient(*args):
            nonlocal count
            count += 1
            if count == 1:
                raise BlockingIOError(errno.EAGAIN, "Synthetic transient local read")
            return original(*args)

        with patch.object(core, "worker", side_effect=first_transient):
            result, code = core.prepare(a)
        self.assertEqual(code, 0, result)
        self.assertEqual(count, 2)
        self.assertTrue(any(x["status"] == "retrying" for x in result["events"]))

    def test_conflict_confirmation_preserves_modified_copy_then_regenerates(self):
        a = self.activity()
        self.assertEqual(self.call("prepare", "--activity", str(a))[0], 0)
        old = next(iter(store.load_catalog(a)["sources"].values()))["bundle"]
        p = a / old / "content.md"
        p.write_text("Preserved manual note", encoding="utf-8")
        self.assertEqual(self.call("prepare", "--activity", str(a))[0], 10)
        code, preview = self.call(
            "resolve-conflict", "--activity", str(a), "--source", "source.docx"
        )
        self.assertEqual(code, 0)
        self.assertTrue(preview["confirmation_required"])
        self.assertEqual(p.read_text(), "Preserved manual note")
        code, r = self.call(
            "resolve-conflict",
            "--activity",
            str(a),
            "--source",
            "source.docx",
            "--confirm",
            preview["confirmation_token"],
        )
        self.assertEqual(code, 0, r)
        self.assertEqual(self.call("prepare", "--activity", str(a))[0], 0)
        self.assertEqual(p.read_text(), "Preserved manual note")
        self.assertNotEqual(
            next(iter(store.load_catalog(a)["sources"].values()))["bundle"], old
        )

    def test_windows_unicode_filename_has_utf8_json_and_real_success(self):
        a = self.activity()
        (a / "originals/source.docx").rename(a / "originals/报告.docx")
        code, result = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 0, result)
        self.assertEqual(result["sources"][0]["source"], "报告.docx")

    def test_word_automatic_numbers_preserved_and_unknown_format_not_ready(self):
        a = self.activity()
        p, w, original = self.verify_numbered_word(a)
        numbering = ET.fromstring(original["word/numbering.xml"])
        for fmt in numbering.findall(".//{" + w + "}numFmt"):
            if fmt.get("{" + w + "}val") == "decimal":
                fmt.set("{" + w + "}val", "unsupported-fixture-format")
        original["word/numbering.xml"] = ET.tostring(numbering)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for name, value in original.items():
                z.writestr(name, value)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 10)
        self.assertFalse(r["ready"])
        self.assertIn(
            "Unsupported numbering format", r["sources"][0]["entry"]["reason"]
        )

    def verify_numbered_word(self, a):
        p = a / "originals/source.docx"
        w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        original = {}
        with zipfile.ZipFile(p) as z:
            original = {n: z.read(n) for n in z.namelist()}
        document = ET.fromstring(original["word/document.xml"])
        body = document.find("{" + w + "}body")
        for value in ["Prepare the data", "Run the analysis"]:
            para = ET.Element("{" + w + "}p")
            props = ET.SubElement(para, "{" + w + "}pPr")
            style = ET.SubElement(props, "{" + w + "}pStyle")
            style.set("{" + w + "}val", "ListNumber")
            run = ET.SubElement(para, "{" + w + "}r")
            ET.SubElement(run, "{" + w + "}t").text = value
            body.insert(len(body) - 1, para)
        original["word/document.xml"] = ET.tostring(document)
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            for name, value in original.items():
                z.writestr(name, value)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 0, r)
        entry = next(iter(store.load_catalog(a)["sources"].values()))
        blocks = "".join(
            json.loads(v)["text"]
            for v in (a / entry["bundle"] / "blocks.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        self.assertIn("1. Prepare the data", blocks)
        self.assertIn("2. Run the analysis", blocks)
        return p, w, original


if __name__ == "__main__":
    unittest.main()
