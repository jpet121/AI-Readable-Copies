"""Real CLI workflows and explicit producer-fault checks with synthetic data only."""

from pathlib import Path
import unittest, subprocess, sys, json, uuid, shutil, time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from copies import core, store

CLI = [sys.executable, "-B", str(ROOT / "copies.py")]


class ControlFixture(unittest.TestCase):
    def setUp(self):
        self.names = []

    def tearDown(self):
        for name in self.names:
            target = (ROOT / "activities" / name).resolve()
            assert target.is_relative_to(
                (ROOT / "activities").resolve()
            ) and target.name.startswith("test-")
            if target.exists():
                shutil.rmtree(target)

    def call(self, *args):
        r = subprocess.run(
            CLI + list(args),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        return r.returncode, json.loads(r.stdout)

    def activity(self, threshold=None):
        name = "test-" + uuid.uuid4().hex
        args = ["init", "--name", name]
        if threshold is not None:
            args += ["--approval-threshold", str(threshold)]
        code, result = self.call(*args)
        self.assertEqual(code, 0, result)
        self.names.append(name)
        a = Path(result["activity"])
        shutil.copyfile(
            ROOT / "tests/fixtures/instructions.docx", a / "originals/source.docx"
        )
        return a


class Controls(ControlFixture):
    def test_large_source_permission_resumes_and_changed_source_needs_new_consent(self):
        a = self.activity(10)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 10)
        event = next(e for e in r["events"] if e.get("approval_required"))
        self.assertEqual(list((a / "ai/sources").iterdir()), [])
        token = event["confirmation_token"]
        code, r = self.call("approve", "--activity", str(a), "--confirm", token)
        self.assertEqual(code, 0, r)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 0, r)
        self.assertTrue(r["ready"])
        with (a / "originals/source.docx").open("ab") as f:
            f.write(b"changed-version")
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 10)
        self.assertTrue(any(e.get("approval_required") for e in r["events"]))
        code, r = self.call("approve", "--activity", str(a), "--confirm", token)
        self.assertNotEqual(code, 0)
        self.assertFalse(r["ready"])

    def test_exact_threshold_does_not_ask_and_missing_scoped_source_is_not_current(
        self,
    ):
        size = (ROOT / "tests/fixtures/instructions.docx").stat().st_size
        a = self.activity(size)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 0, r)
        (a / "originals/source.docx").unlink()
        code, r = self.call("prepare", "--activity", str(a), "--scope", "source.docx")
        self.assertEqual(code, 10)
        cat = store.load_catalog(a)
        self.assertEqual(next(iter(cat["sources"].values()))["status"], "unavailable")

    def test_disabled_origins_do_not_initiate_but_manual_can_run(self):
        a = self.activity()
        for origin in ["watch", "schedule"]:
            code, r = self.call("prepare", "--activity", str(a), "--origin", origin)
            self.assertEqual(code, 10)
            self.assertEqual(r["status"], "disabled")
        code, r = self.call(
            "modes", "--activity", str(a), "--mode", "before-task", "--enabled", "no"
        )
        self.assertEqual(code, 0)
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 10)
        self.assertEqual(r["status"], "disabled")
        self.assertFalse(store.load_catalog(a)["sources"])
        code, r = self.call("prepare", "--activity", str(a), "--origin", "manual")
        self.assertEqual(code, 0, r)

    def test_edited_generated_copy_is_preserved_and_non_ready(self):
        a = self.activity()
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 0, r)
        e = next(iter(store.load_catalog(a)["sources"].values()))
        p = a / e["bundle"] / "content.md"
        p.write_text("Owner-edited synthetic note", encoding="utf-8")
        code, r = self.call("prepare", "--activity", str(a))
        self.assertEqual(code, 10)
        self.assertEqual(p.read_text(), "Owner-edited synthetic note")
        self.assertEqual(
            next(iter(store.load_catalog(a)["sources"].values()))["status"], "conflict"
        )

    def test_path_traversal_rejected_by_actual_store(self):
        a = self.activity()
        with self.assertRaises(store.NonReady):
            store.safe(a, a / ".." / "other")

    def test_incomplete_adapter_bundle_cannot_be_published_ready(self):
        a = self.activity()

        def corrupt(activity, path, e, deadline):
            self.assertEqual(activity, a)
            self.assertEqual(path, "source.docx")
            self.assertIsInstance(deadline, float)
            stage = a / ".runtime/staging/broken"
            stage.mkdir()
            (stage / "files.jsonl").write_text("")
            store.atomic(
                stage / "manifest.json",
                {
                    "source_sha256": e["sha256"],
                    "profile": e["profile"],
                    "revision": e["revision"],
                    "files_index_sha256": store.digest_file(stage / "files.jsonl"),
                },
            )
            return stage, {"complete": True, "limitations": []}

        with patch.object(core, "worker", side_effect=corrupt):
            r, code = core.prepare(a)
        self.assertEqual(code, 10)
        self.assertFalse(r["ready"])
        self.assertFalse(
            next(iter(store.load_catalog(a)["sources"].values())).get("bundle")
        )

    def test_simultaneous_cli_prepares_publish_only_one_generation(self):
        a = self.activity()
        processes = [
            subprocess.Popen(
                CLI + ["prepare", "--activity", str(a)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
            for _ in range(2)
        ]
        for p in processes:
            out, err = p.communicate(timeout=30)
            self.assertEqual(p.returncode, 0, out + err)
            self.assertTrue(json.loads(out)["ready"])
        bundles = list((a / "ai/sources").glob("*/*"))
        self.assertEqual(len(bundles), 1)

    def test_new_source_during_preparation_prevents_all_scope_false_ready(self):
        a = self.activity()
        p = subprocess.Popen(
            CLI + ["prepare", "--activity", str(a)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        end = time.monotonic() + 10
        while (
            not (a / ".runtime/conversion.lock").exists()
            and p.poll() is None
            and time.monotonic() < end
        ):
            time.sleep(0.005)
        self.assertIsNone(
            p.poll(), "Could not establish active conversion interleaving"
        )
        shutil.copyfile(a / "originals/source.docx", a / "originals/new.docx")
        out, err = p.communicate(timeout=30)
        self.assertEqual(p.returncode, 10, out + err)
        r = json.loads(out)
        self.assertFalse(r["ready"])
        self.assertTrue(
            any(s["source"] == "new.docx" and not s["ready"] for s in r["sources"])
        )


class Recovery(ControlFixture):
    def test_initial_pointer_interrupted(self):
        a = self.activity()
        (a / "CURRENT.json").unlink()
        result, code = core.prepare(a)
        self.assertEqual(code, 0, result)
        self.assertEqual(len(core.load_catalog(a)["sources"]), 1)

    def check_refusal(self, a):
        pointer = a / "CURRENT.json"
        pointer.rename(a / "saved.json")
        def snapshot():
            return {p: p.read_bytes() for p in (a / "ai").rglob("*") if p.is_file()}
        before = snapshot()
        with self.assertRaises(store.NonReady):
            core.prepare(a)
        self.assertFalse(pointer.exists())
        self.assertEqual(before, snapshot())

    def test_populated_pointer_loss(self):
        a = self.activity()
        result, code = core.prepare(a)
        self.assertEqual(code, 0, result)
        self.check_refusal(a)
        (a / "saved.json").rename(a / "CURRENT.json")
        self.assertEqual(len(core.load_catalog(a)["sources"]), 1)

    def test_corrupt_initial_index(self):
        a = self.activity()
        next((a / "ai/catalogs").glob("*/FILES.md")).write_text("damaged")
        self.check_refusal(a)


if __name__ == "__main__":
    unittest.main()
