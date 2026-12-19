"""Exercise explicit batch disposal with isolated synthetic data and real locks."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / 'scripts'), str(PROJECT / 'src')]
import clean_batch as clean
import human_folders as human
from copies.store import NonReady, lock


class CleanBatch(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / 'app'
        self.root.mkdir()
        human.dirs(self.root)
        human.core.init_activity(self.root, 'easy-button-library')
        self.activity = self.root / 'activities/easy-button-library'
        (self.activity / 'originals/Saved.pdf').write_bytes(b'Saved snapshot')
        (self.activity / '.runtime/staging/progress').write_bytes(b'Saved progress')
        (self.root / '.runtime/human/staging/export.md').write_bytes(b'Cached export')
        (self.root / 'build/human-history/Old.md').write_bytes(b'Prior summary')
        human.save(self.root, {'schema': 1, 'books': {'Saved.pdf': {}}, 'consents': {}, 'pending': None})

    def test_cleanup_removes_only_batch_data_and_next_conversion_starts_fresh(self):
        protected = [self.root / 'copies.py', self.root / 'models/model.bin',
                     self.root / 'activities/another-project/originals/Keep.pdf',
                     self.root.parent / 'AI-Readable Media/Book.md']
        for p in protected:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b'Keep exactly')
        plan = clean.preview(self.root)
        result = clean.cleanup(self.root, confirmation=plan['token'])
        self.assertGreater(result['bytes'], 0)
        self.assertFalse(self.activity.exists())
        self.assertEqual(human.state(self.root)['books'], {})
        for p in protected:
            self.assertEqual(p.read_bytes(), b'Keep exactly')
        self.assertEqual(human.process_inputs(self.root), 0)
        self.assertEqual(human.state(self.root)['books'], {})

    def test_preview_is_read_only(self):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        plan = clean.preview(self.root)
        after = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        self.assertEqual(before, after)
        self.assertGreater(plan['files'], 0)

    def test_nonempty_public_folders_preserve_everything(self):
        for name in ('Input', 'Output'):
            p = self.root / name / '.keep'
            p.write_bytes(b'Owner file')
            with self.assertRaisesRegex(NonReady, 'Empty ' + name):
                clean.cleanup(self.root, ask=lambda _: 'CLEAN')
            self.assertTrue(self.activity.exists())
            self.assertEqual(p.read_bytes(), b'Owner file')
            p.unlink()

    def test_cancellation_and_stale_confirmation_delete_nothing(self):
        with self.assertRaisesRegex(NonReady, 'canceled'):
            clean.cleanup(self.root, ask=lambda _: 'NO')
        token = clean.preview(self.root)['token']
        (self.activity / 'originals/Added.pdf').write_bytes(b'Added after preview')
        with self.assertRaisesRegex(NonReady, 'exact confirmation'):
            clean.cleanup(self.root, confirmation=token)
        self.assertTrue((self.activity / 'originals/Added.pdf').exists())

    def test_new_input_during_confirmation_cancels_cleanup(self):
        def add_input(_):
            (self.root / 'Input/New.pdf').write_bytes(b'Next batch')
            return 'CLEAN'
        with self.assertRaisesRegex(NonReady, 'Empty Input'):
            clean.cleanup(self.root, ask=add_input)
        self.assertTrue(self.activity.exists())

    def test_pending_publication_is_preserved(self):
        saved = human.state(self.root)
        saved['pending'] = {'stage': 'saved unfinished publication'}
        human.save(self.root, saved)
        with self.assertRaisesRegex(NonReady, 'publication is unfinished'):
            clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertEqual(human.state(self.root)['pending'], saved['pending'])

    def test_busy_engine_and_enabled_watch_are_preserved(self):
        with lock(self.activity / '.runtime/conversion.lock'):
            with self.assertRaisesRegex(NonReady, 'Active/busy'):
                clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        settings = human.core.config(self.activity)
        settings['modes']['watch'] = True
        human.atomic(self.activity / 'activity.json', settings)
        with self.assertRaisesRegex(NonReady, 'Disable activity'):
            clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertTrue(self.activity.exists())

    def test_running_converter_excludes_cleanup(self):
        code = ('import sys,time;from pathlib import Path;'
                f'sys.path.insert(0,{str(PROJECT / "scripts")!r});'
                'import human_folders as h;ctx=h.run_lock(Path(sys.argv[1]));'
                'ctx.__enter__();print("locked",flush=True);time.sleep(30)')
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}
        child = subprocess.Popen([sys.executable, '-B', '-c', code, str(self.root)],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **options)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'locked')
            with self.assertRaisesRegex(NonReady, 'already running'):
                clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        finally:
            child.terminate()
            child.communicate(timeout=5)
        self.assertTrue(self.activity.exists())

    def test_nested_junction_and_hardlink_do_not_touch_outside_files(self):
        outside = self.root.parent / 'outside'
        outside.mkdir()
        keep = outside / 'Keep.pdf'
        keep.write_bytes(b'Outside original')
        alias = self.activity / 'originals/alias'
        if os.name == 'nt':
            result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(alias), str(outside)],
                                    capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            alias.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(NonReady):
            clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        alias.rmdir() if os.name == 'nt' else alias.unlink()
        os.link(keep, self.activity / 'originals/hardlink.pdf')
        with self.assertRaises(NonReady):
            clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertEqual(keep.read_bytes(), b'Outside original')

    def test_interrupted_deletion_blocks_conversion_and_retry_finishes(self):
        plan = clean.preview(self.root)
        original = clean.shutil.rmtree
        count = 0
        def fail_second(path):
            nonlocal count
            count += 1
            if count == 2:
                raise OSError('Synthetic interruption')
            original(path)
        with patch.object(clean.shutil, 'rmtree', side_effect=fail_second):
            with self.assertRaisesRegex(OSError, 'Synthetic interruption'):
                clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertTrue(human.internal(self.root, clean.PENDING).exists())
        with self.assertRaisesRegex(NonReady, 'interrupted'):
            human.process_inputs(self.root)
        receipt = clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertFalse(human.internal(self.root, clean.PENDING).exists())
        self.assertEqual(human.state(self.root)['books'], {})
        self.assert_receipt_matches(receipt, plan)

    def assert_receipt_matches(self, receipt, plan):
        self.assertEqual(receipt['removed_targets'], plan['targets'])
        self.assertEqual(receipt['files'], plan['files'])
        self.assertEqual(receipt['bytes'], plan['bytes'])

    def test_retry_after_receipt_write_failure_preserves_deleted_totals(self):
        plan = clean.preview(self.root)
        atomic = clean.atomic

        def fail_receipt(path, data):
            if path.name == 'last-cleanup.json':
                raise OSError('receipt unavailable')
            return atomic(path, data)

        with patch.object(clean, 'atomic', fail_receipt), self.assertRaisesRegex(OSError, 'receipt unavailable'):
            clean.cleanup(self.root, confirmation=plan['token'])
        marker = human.internal(self.root, clean.PENDING)
        self.assertTrue(marker.exists())
        retry = clean.preview(self.root)
        self.assertFalse(retry['targets'])
        receipt = clean.cleanup(self.root, confirmation=retry['token'])
        self.assert_receipt_matches(receipt, plan)
        self.assertFalse(marker.exists())

    def test_changed_remainder_uses_newly_confirmed_totals(self):
        plan = clean.preview(self.root)
        remaining = self.root / plan['targets'][1]
        original = clean.shutil.rmtree

        def interrupt(path):
            if path == remaining:
                raise OSError('Synthetic interruption')
            original(path)

        with patch.object(clean.shutil, 'rmtree', interrupt):
            with self.assertRaisesRegex(OSError, 'Synthetic interruption'):
                clean.cleanup(self.root, confirmation=plan['token'])
        (remaining / 'new').write_bytes(b'New data')
        fresh = clean.preview(self.root)
        receipt = clean.cleanup(self.root, confirmation=fresh['token'])
        self.assert_receipt_matches(receipt, fresh)

    def test_missing_public_directories_and_nothing_to_clean_are_supported(self):
        (self.root / 'Input').rmdir()
        (self.root / 'Output').rmdir()
        clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        result = clean.cleanup(self.root, ask=lambda _: self.fail('Empty batch prompted'))
        self.assertEqual(result['files'], 0)
        receipt = human.read(self.root / '.runtime/human/last-cleanup.json')
        self.assertGreater(receipt['files'], 0)

    def test_partially_deleted_activity_without_config_can_be_retried(self):
        original = clean.shutil.rmtree
        def interrupt(path):
            (path / 'activity.json').unlink()
            raise OSError('Partial activity removal')
        with patch.object(clean.shutil, 'rmtree', side_effect=interrupt):
            with self.assertRaisesRegex(OSError, 'Partial activity'):
                clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertTrue(self.activity.exists())
        clean.cleanup(self.root, ask=lambda _: 'CLEAN')
        self.assertFalse(self.activity.exists())


if __name__ == '__main__':
    unittest.main()
