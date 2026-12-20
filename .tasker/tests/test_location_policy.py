"""Owner-scoped cloud paths and real filesystem containment controls."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from copies import core, location, store


class LocationPolicy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.workspace = self.base / "OneDrive" / "Desktop" / "AI-Readable Copies"
        self.workspace.mkdir(parents=True)
        self.root_patch = patch.object(location, "WORKSPACE_ROOT", self.workspace)
        self.root_patch.start()
        self.env_patch = patch.dict(
            os.environ, {"OneDrive": str(self.base / "OneDrive")}
        )
        self.env_patch.start()

    def tearDown(self):
        self.env_patch.stop()
        self.root_patch.stop()
        self.temp.cleanup()

    def policy(self, **changes):
        value = {
            "schema": 1,
            "allow_onedrive": True,
            "approved_workspace": str(self.workspace),
        }
        value.update(changes)
        (self.workspace / ".location-policy.json").write_text(
            json.dumps(value), encoding="utf-8"
        )

    def test_cloud_tag_allowlist_is_exact(self):
        for nibble in range(16):
            self.assertTrue(location.is_cloud_tag(0x9000001A | (nibble << 12)))
        for tag in (
            0,
            0xA0000003,
            0xA000000C,
            0x80000017,
            0x9000001B,
            0x9001001A,
            0xB000001A,
            -1,
            None,
            "0x9000001a",
        ):
            self.assertFalse(location.is_cloud_tag(tag), repr(tag))

    def test_metadata_requires_authorization_only_for_exact_cloud_family(self):
        ordinary = SimpleNamespace(st_file_attributes=0x20, st_reparse_tag=0)
        self.assertTrue(location.metadata_allowed(ordinary, cloud_authorized=False))
        for nibble in range(16):
            info = SimpleNamespace(
                st_file_attributes=0x420, st_reparse_tag=0x9000001A | (nibble << 12)
            )
            self.assertFalse(location.metadata_allowed(info, cloud_authorized=False))
            self.assertTrue(location.metadata_allowed(info, cloud_authorized=True))
        for tag in (0, 0xA0000003, 0xA000000C, 0x80000017, 0xB000001A):
            info = SimpleNamespace(st_file_attributes=0x400, st_reparse_tag=tag)
            self.assertFalse(
                location.metadata_allowed(info, cloud_authorized=True), hex(tag)
            )
        self.assertFalse(
            location.metadata_allowed(
                SimpleNamespace(st_file_attributes=0, st_reparse_tag=0xA000000C),
                cloud_authorized=True,
            )
        )

    def test_policy_authorizes_only_fixed_workspace_and_descendants(self):
        self.assertFalse(location.cloud_path_authorized(self.workspace))
        self.policy()
        self.assertTrue(location.cloud_path_authorized(self.workspace))
        self.assertTrue(
            location.cloud_path_authorized(self.workspace / "activities" / "example")
        )
        for path in (
            self.workspace.parent,
            self.workspace.with_name("AI-Readable Copies-other"),
            self.base / "unrelated",
        ):
            self.assertFalse(location.cloud_path_authorized(path), str(path))
        self.assertTrue(
            location.cloud_path_authorized(
                self.workspace.parent, include_ancestors=True
            )
        )
        self.assertFalse(
            location.cloud_path_authorized(
                self.base / "unrelated", include_ancestors=True
            )
        )

    def test_invalid_or_mismatched_policy_cannot_authorize(self):
        for changes in (
            {"schema": 2},
            {"allow_onedrive": False},
            {"allow_onedrive": 1},
            {"approved_workspace": str(self.workspace.parent)},
            {"approved_workspace": "relative/path"},
        ):
            self.policy(**changes)
            self.assertFalse(
                location.cloud_path_authorized(self.workspace), repr(changes)
            )
        (self.workspace / ".location-policy.json").write_text(
            "{malformed", encoding="utf-8"
        )
        self.assertFalse(location.cloud_path_authorized(self.workspace))

    def test_location_validation_respects_onedrive_owner_boundary(self):
        ordinary = self.base / "ordinary"
        ordinary.mkdir()
        location.validate_workspace(ordinary)
        with self.assertRaises(ValueError):
            location.validate_workspace(self.workspace)
        self.policy()
        location.validate_workspace(self.workspace)
        location.validate_workspace(self.workspace / "activities" / "new")
        sibling = self.workspace.with_name("unapproved")
        sibling.mkdir()
        with self.assertRaises(ValueError):
            location.validate_workspace(sibling)

    def test_core_reports_location_failure_as_nonready(self):
        with self.assertRaises(store.NonReady):
            core.validate_location(self.workspace)

    def test_missing_component_is_allowed_but_metadata_failure_is_refused(self):
        self.assertTrue(location.component_allowed(self.base / "missing"))
        with patch.object(
            Path, "lstat", side_effect=PermissionError("synthetic denial")
        ):
            self.assertFalse(location.component_allowed(self.workspace))

    def test_hardlinks_and_lexical_escapes_remain_rejected(self):
        root = self.base / "ordinary"
        root.mkdir()
        original = root / "original.txt"
        original.write_text("synthetic fixture", encoding="utf-8")
        linked = root / "linked.txt"
        os.link(original, linked)
        for path in (original, linked, root / ".." / "outside", self.base / "outside"):
            with self.assertRaises(store.NonReady):
                store.safe(root, path, False)

    def test_safety_code_changes_profile_without_rebinding_old_generation(self):
        self.policy()
        activity = Path(
            core.init_activity(self.workspace, "profile-fixture")["activity"]
        )
        shutil.copyfile(
            ROOT / "tests/fixtures/instructions.docx",
            activity / "originals/source.docx",
        )
        settings = core.config(activity)
        old_profile = core.profile(settings)
        self.assertEqual(core.profile(settings), old_profile)
        actual_digest = core.digest_file

        def changed_safety_digest(path, *args, **kwargs):
            if Path(path).name == "location.py":
                return "f" * 64
            return actual_digest(path, *args, **kwargs)

        entry, event = core.reconcile_one(activity, "source.docx", "manual")
        self.assertIsNone(event)
        historical_bundle = "ai/sources/historical-generation"
        with store.lock(activity / ".runtime/publication.lock"):
            catalog = store.load_catalog(activity)
            catalog["sources"][core.sid("source.docx")].update(
                status="ready", bundle=historical_bundle
            )
            store.commit(activity, catalog)
        original_stat = entry["source_stat"]
        with patch.object(core, "digest_file", side_effect=changed_safety_digest):
            self.assertNotEqual(core.profile(settings), old_profile)
            changed, event = core.reconcile_one(activity, "source.docx", "manual")
        self.assertIsNone(event)
        self.assertEqual(changed["status"], "pending")
        self.assertEqual(changed["last_good"], historical_bundle)
        self.assertEqual(changed["source_stat"], original_stat)
        self.assertEqual(changed["revision"], entry["revision"] + 1)
        self.assertNotEqual(changed["profile"], old_profile)
        self.assertNotIn("bundle", changed)

    @unittest.skipUnless(os.name == "posix", "POSIX directory symlink")
    def test_symlink_replaced_originals_root_is_refused_before_final_discovery(self):
        self.policy()
        activity = Path(core.init_activity(self.workspace, "root-swap")["activity"])
        invocation = core.Preparation(activity, None, "manual")
        pointer = (activity / "CURRENT.json").read_bytes()
        (activity / "originals").rename(activity / "parked-originals")
        outside = self.base / "outside-originals"
        outside.mkdir()
        (activity / "originals").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(store.NonReady):
            invocation.finish()
        self.assertEqual((activity / "CURRENT.json").read_bytes(), pointer)

    @unittest.skipUnless(os.name == "nt", "Windows junction semantics")
    def test_replaced_originals_root_is_refused_before_final_discovery(self):
        self.policy()
        activity = Path(core.init_activity(self.workspace, "root-swap")["activity"])
        invocation = core.Preparation(activity, None, "manual")
        pointer = (activity / "CURRENT.json").read_bytes()
        (activity / "originals").rename(activity / "parked-originals")
        outside = self.base / "outside-originals"
        outside.mkdir()
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(activity / "originals"), str(outside)],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        with self.assertRaises(store.NonReady):
            invocation.finish()
        self.assertEqual((activity / "CURRENT.json").read_bytes(), pointer)

    @unittest.skipUnless(os.name == "nt", "Windows junction semantics")
    def test_real_junction_rejected_inside_root_and_above_supplied_root(self):
        root = self.base / "ordinary"
        root.mkdir()
        target = root / "actual"
        target.mkdir()
        (target / "file.txt").write_text("synthetic fixture", encoding="utf-8")
        junction = root / "alias"
        result = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(target)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(location.component_allowed(junction))
        with self.assertRaises(store.NonReady):
            store.safe(root, junction / "file.txt")
        with self.assertRaises(store.NonReady):
            store.safe(junction, junction / "file.txt")
        with self.assertRaises(ValueError):
            location.validate_workspace(junction)

    def test_dangling_symlink_is_not_treated_as_missing_ordinary_path(self):
        root = self.base / "ordinary"
        root.mkdir()
        link = root / "dangling"
        try:
            link.symlink_to(root / "missing")
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            target = root / "missing"
            target.mkdir()
            subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(link), str(target)], check=True)
            target.rmdir()
            # Windows may reject traversal of a junction even when its target is gone.
            self.assertFalse(target.exists())
            self.assertTrue(link.is_junction())
        else:
            self.assertFalse(link.exists())
        self.assertFalse(location.component_allowed(link))
        with self.assertRaises(store.NonReady):
            store.safe(root, link, False)

    def test_dangling_link_metadata_is_checked_before_exists(self):
        info = SimpleNamespace(st_file_attributes=0x400, st_reparse_tag=0xA000000C)
        with (
            patch.object(Path, "lstat", return_value=info),
            patch.object(Path, "exists", return_value=False),
            patch.object(Path, "is_symlink", return_value=True),
        ):
            self.assertFalse(location.component_allowed(self.base / "dangling"))


if __name__ == "__main__":
    unittest.main()
