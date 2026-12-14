"""Exercise processing identity and bounded worker diagnostics using synthetic data."""

from pathlib import Path
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from copies import core
sys.path.insert(0, str(ROOT / "tests"))
from test_controls import ControlFixture


class EngineContracts(unittest.TestCase):
    def test_interrupted_worker_preserves_already_queued_diagnostics(self):
        original_popen = subprocess.Popen
        scripts = iter(("import time;print('queued interruption evidence',flush=True);time.sleep(10)", "print('successful retry evidence')"))
        def noisy_worker(command, **options):
            self.assertIn('_worker', command)
            self.assertNotIn('CRASH_DUMP_ENABLE', options['env'])
            return original_popen([sys.executable, '-B', '-c', next(scripts)], **options)
        def interrupt(*arguments):
            process, output = arguments[:2]
            deadline = min(time.monotonic() + 2, arguments[-1])
            while output.pending.empty() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.005)
            self.assertFalse(output.pending.empty())
            raise core.Deferred('Synthetic interruption after diagnostic buffering')
        with tempfile.TemporaryDirectory() as directory:
            activity = Path(directory)
            (activity / '.runtime/logs').mkdir(parents=True)
            stage = activity / '.runtime/staging/source'
            stage.mkdir(parents=True)
            with patch.dict(core.os.environ, {'CRASH_DUMP_ENABLE': '1'}), patch.object(core.subprocess, 'Popen', side_effect=noisy_worker):
                with patch.object(core, 'monitor_child', side_effect=interrupt), self.assertRaisesRegex(core.Deferred, 'Synthetic interruption after diagnostic buffering'):
                    core.run_child(activity, stage, core.DEFAULT, time.monotonic() + 5, 'interrupted-run', 'source.docx')
                core.run_child(activity, stage, core.DEFAULT, time.monotonic() + 5, 'interrupted-run', 'source.docx')
            diagnostic = activity / '.runtime/logs/prepare-interrupted-run.jsonl'
            records = [json.loads(line) for line in diagnostic.read_text(encoding='utf-8').splitlines()]
            output = ''.join(record.get('output', '') for record in records)
            self.assertEqual(output.count('queued interruption evidence'), 1)
            self.assertEqual(output.count('successful retry evidence'), 1)
            self.assertEqual(records[-1]['worker_exit'], 0)

    def test_launched_cli_changes_invalidate_profile_and_trigger_toggles_do_not(self):
        with tempfile.TemporaryDirectory() as directory:
            clone = Path(directory)
            package = clone / "src/copies"
            package.mkdir(parents=True)
            for source in (ROOT / "src/copies").glob("*.py"):
                shutil.copyfile(source, package / source.name)
            cli = clone / "copies.py"
            shutil.copyfile(ROOT / "copies.py", cli)
            with patch.object(core, "__file__", str(package / "core.py")):
                original = core.profile(core.DEFAULT)
                settings = {**core.DEFAULT, "modes": {"before-task": False}}
                self.assertEqual(original, core.profile(settings))
                text = cli.read_text(encoding="utf-8")
                text, mutations = re.subn(r"run\(\w+\.request\)", "raise RuntimeError('Synthetic changed dispatch')", text)
                self.assertEqual(mutations, 1)
                cli.write_text(text, encoding="utf-8")
                changed_cli = core.profile(core.DEFAULT)
                self.assertNotEqual(original, changed_cli)
                module = package / "core.py"
                module.write_text(module.read_text() + "\n# changed module\n")
                self.assertNotEqual(changed_cli, core.profile(core.DEFAULT))

    def test_bounded_pipe_preserves_all_unicode_output(self):
        payload = 'Synthetic 漢字 "quoted" line\n' * 30_000
        command = "import sys;sys.stdout.buffer.write(('Synthetic 漢字 \\\"quoted\\\" line\\n'*30000).encode('utf-8'))"
        process = subprocess.Popen([sys.executable, '-B', '-c', command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        journal = io.StringIO()
        output = core.WorkerOutput(process.stdout, journal, 'synthetic.docx')
        try:
            with tempfile.TemporaryDirectory() as directory:
                core.monitor_child(process, output, Path(directory), core.DEFAULT, time.monotonic() + 10)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            output.close()
        records = [json.loads(line) for line in journal.getvalue().splitlines()]
        self.assertEqual(''.join(record['output'] for record in records), payload)
        self.assertTrue(all(len(record['output'].encode('utf-8')) <= 4099 for record in records))

    def test_diagnostic_writer_failure_is_observable(self):
        process = subprocess.Popen([sys.executable, '-B', '-c', "print('retained diagnostic')"], stdout=subprocess.PIPE)
        journal = unittest.mock.Mock()
        journal.write.side_effect = OSError('Synthetic diagnostic writer failure')
        output = core.WorkerOutput(process.stdout, journal, 'synthetic.docx')
        try:
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(OSError, 'Synthetic diagnostic writer failure'):
                    core.monitor_child(process, output, Path(directory), core.DEFAULT, time.monotonic() + 5)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            output.close()

    def test_child_deadline_remains_bounded_while_pipe_is_idle(self):
        process = subprocess.Popen([sys.executable, '-B', '-c', 'import time;time.sleep(10)'], stdout=subprocess.PIPE)
        output = core.WorkerOutput(process.stdout, io.StringIO(), 'synthetic.docx')
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory() as directory:
                with self.assertRaises(core.Deferred):
                    core.monitor_child(process, output, Path(directory), core.DEFAULT, started + .15)
        finally:
            process.kill()
            process.wait()
            output.close()
        self.assertLess(time.monotonic() - started, 2)

    def test_failed_worker_retains_output_and_exit_in_valid_jsonl(self):
        original_popen = subprocess.Popen
        def failing_worker(command, **options):
            self.assertIn('_worker', command)
            return original_popen([sys.executable, '-B', '-c', "import sys;print('synthetic failure evidence');sys.exit(7)"], **options)
        with tempfile.TemporaryDirectory() as directory:
            activity = Path(directory)
            (activity / '.runtime/logs').mkdir(parents=True)
            stage = activity / '.runtime/staging/source'
            stage.mkdir(parents=True)
            with patch.object(core.subprocess, 'Popen', side_effect=failing_worker):
                with self.assertRaisesRegex(core.NonReady, 'Conversion failed; inspect local diagnostics'):
                    core.run_child(activity, stage, core.DEFAULT, time.monotonic() + 5, 'synthetic-run', 'source.docx')
            diagnostic = activity / '.runtime/logs/prepare-synthetic-run.jsonl'
            records = [json.loads(line) for line in diagnostic.read_text(encoding='utf-8').splitlines()]
            self.assertIn('synthetic failure evidence', ''.join(record.get('output', '') for record in records))
            self.assertEqual(records[-1]['worker_exit'], 7)
            self.assertFalse(list((activity / '.runtime/logs').glob('*.log')))


class EnginePreparation(ControlFixture):
    def test_string_scope_prepares_one_complete_original_path(self):
        activity = self.activity()
        source = activity / 'originals/source.docx'
        before = source.read_bytes()
        result, code = core.prepare(activity, 'source.docx', 'manual')
        self.assertEqual(code, 0, result)
        self.assertTrue(result['ready'])
        self.assertEqual([item['source'] for item in result['sources']], ['source.docx'])
        self.assertEqual(source.read_bytes(), before)

    def test_two_sources_share_one_invocation_jsonl_without_log_files(self):
        activity = self.activity()
        shutil.copyfile(activity / 'originals/source.docx', activity / 'originals/second.docx')
        code, result = self.call('prepare', '--activity', str(activity))
        self.assertEqual(code, 0, result)
        diagnostics = list((activity / '.runtime/logs').glob('prepare-*.jsonl'))
        self.assertEqual(len(diagnostics), 1)
        records = [json.loads(line) for line in diagnostics[0].read_text(encoding='utf-8').splitlines()]
        exits = [record for record in records if 'worker_exit' in record]
        self.assertEqual({record['source'] for record in exits}, {'source.docx', 'second.docx'})
        self.assertEqual({record['worker_exit'] for record in exits}, {0})
        self.assertFalse(list((activity / '.runtime/logs').glob('*.log')))
        entries = core.load_catalog(activity)['sources'].values()
        self.assertTrue(all('_run_id' not in entry for entry in entries))

    def test_valid_retry_counts_return_success_or_raise_exhausted_error(self):
        activity = self.activity()
        invocation = core.Preparation(activity, ['source.docx'], 'manual')
        entry = {'revision': 1, 'sha256': 'synthetic', 'profile': 'synthetic'}
        for retries in (0, 1):
            invocation.settings['retry_transient'] = retries
            with patch.object(core, 'worker', return_value=('stage', 'result')) as worker:
                self.assertEqual(invocation.attempt('source.docx', entry), ('stage', 'result'))
                self.assertEqual(worker.call_count, 1)
            with patch.object(core, 'worker', side_effect=OSError(core.errno.EBUSY, 'Synthetic busy')) as worker:
                with self.assertRaises(OSError):
                    invocation.attempt('source.docx', entry)
                self.assertEqual(worker.call_count, retries + 1)

    def test_retry_does_not_wait_past_remaining_deadline(self):
        activity = self.activity()
        invocation = core.Preparation(activity, ['source.docx'], 'manual')
        invocation.deadline = time.monotonic() + .15
        entry = {'revision': 1, 'sha256': 'synthetic', 'profile': 'synthetic'}
        with patch.object(core, 'worker', side_effect=OSError(core.errno.EBUSY, 'Synthetic busy')) as worker:
            with self.assertRaises(OSError):
                invocation.attempt('source.docx', entry)
            self.assertEqual(worker.call_count, 1)


class ConsentObservations(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.activity = Path(core.init_activity(Path(temporary.name), 'consent', 8)['activity'])
        for name in ('source.docx', 'neighbor.docx'):
            path = self.activity / 'originals' / name
            path.write_bytes(b'Synthetic permission-bound original bytes')
            request = core.preview_approval(self.activity, name)
            core.approve(self.activity, request['confirmation_token'])
        self.source = self.activity / 'originals/source.docx'
        self.original = core.fingerprint(self.source)
        self.permission = self.activity / '.runtime/approvals' / ('allowed-' + core.signature(self.source.name) + '.json')
        self.grant = core.read(self.permission)
        self.token = self.grant['confirmed_token']
        self.parked = self.activity / 'parked-original.docx'

    def prepare(self):
        with patch.object(core, 'verify_model_assets', return_value=None):
            with patch.object(core, 'worker', side_effect=core.Deferred('Synthetic extraction deferred')):
                return core.prepare(self.activity, [self.source.name], 'manual')

    def assert_restored_requires_new_consent(self):
        current = core.fingerprint(self.source)
        self.assertEqual(current, self.original)
        record = core.read(self.permission)
        self.assertTrue(record['revoked'])
        self.assertEqual(record['epoch'], self.grant.get('epoch', 0) + 1)
        self.assertFalse(core.allowed(self.activity, self.source.name, current))
        with self.assertRaises(core.NonReady):
            core.approve(self.activity, self.token)
        history = list((self.activity / '.runtime/approvals/history').glob('revoked-*.json'))
        self.assertTrue(any(core.read(path)['fingerprint'] == self.original for path in history))
        neighbor = self.activity / 'originals/neighbor.docx'
        self.assertTrue(core.allowed(self.activity, neighbor.name, core.fingerprint(neighbor)))
        request = core.preview_approval(self.activity, self.source.name)
        core.approve(self.activity, request['confirmation_token'])
        self.assertTrue(core.allowed(self.activity, self.source.name, current))

    def test_directory_observation_revokes_before_hash_and_restore_needs_new_consent(self):
        self.source.rename(self.parked)
        self.source.mkdir()
        with patch.object(core, 'fingerprint', wraps=core.fingerprint) as fingerprint:
            result, code = self.prepare()
        self.assertEqual(code, 10, result)
        self.assertFalse(result['ready'])
        self.assertTrue(core.read(self.permission).get('revoked', False))
        self.assertEqual(fingerprint.call_count, 0)
        self.source.rmdir()
        self.parked.rename(self.source)
        self.assert_restored_requires_new_consent()

    def test_absence_observation_and_restore_need_new_consent(self):
        self.source.rename(self.parked)
        result, code = self.prepare()
        self.assertEqual(code, 10, result)
        self.parked.rename(self.source)
        self.assert_restored_requires_new_consent()

    def test_changed_and_below_threshold_replacements_revoke_before_restore(self):
        for content in (b'x', b'Different synthetic source requiring new permission'):
            with self.subTest(bytes=len(content)):
                self.grant = core.read(self.permission)
                self.token = self.grant['confirmed_token']
                self.source.rename(self.parked)
                self.source.write_bytes(content)
                result, code = self.prepare()
                self.assertEqual(code, 10, result)
                self.source.unlink()
                self.parked.rename(self.source)
                self.assert_restored_requires_new_consent()

    def test_unsafe_hardlink_observation_revokes_without_hashing(self):
        self.source.rename(self.parked)
        self.source.hardlink_to(self.parked)
        with patch.object(core, 'fingerprint', wraps=core.fingerprint) as fingerprint:
            result, code = self.prepare()
        self.assertEqual(code, 10, result)
        self.assertTrue(core.read(self.permission).get('revoked', False))
        self.assertEqual(fingerprint.call_count, 0)
        self.source.unlink()
        self.parked.rename(self.source)
        self.assert_restored_requires_new_consent()

    def test_unchanged_approved_source_and_exact_threshold_remain_allowed(self):
        result, code = self.prepare()
        self.assertEqual(code, 10, result)
        self.assertEqual(core.read(self.permission), self.grant)
        self.assertTrue(core.allowed(self.activity, self.source.name, core.fingerprint(self.source)))
        boundary = self.activity / 'originals/boundary.docx'
        boundary.write_bytes(b'exactly8')
        entry, event = core.reconcile_one(self.activity, boundary.name, 'manual')
        self.assertIsNone(event)
        self.assertEqual(entry['status'], 'pending')
        self.assertTrue(core.allowed(self.activity, boundary.name, core.fingerprint(boundary)))

    def test_new_preview_cannot_survive_another_observed_directory_replacement(self):
        self.source.rename(self.parked)
        self.source.mkdir()
        self.prepare()
        self.source.rmdir()
        self.parked.rename(self.source)
        request = core.preview_approval(self.activity, self.source.name)
        self.source.rename(self.parked)
        self.source.mkdir()
        self.prepare()
        self.source.rmdir()
        self.parked.rename(self.source)
        with self.assertRaises(core.NonReady):
            core.approve(self.activity, request['confirmation_token'])

    def test_first_unapproved_preview_is_revoked_by_an_observed_replacement(self):
        fresh = self.activity / 'originals/unapproved.docx'
        fresh.write_bytes(b'Synthetic source without any accepted grant')
        request = core.preview_approval(self.activity, fresh.name)
        parked = self.activity / 'unapproved-parked.docx'
        fresh.rename(parked)
        fresh.mkdir()
        with patch.object(core, 'verify_model_assets', return_value=None):
            result, code = core.prepare(self.activity, [fresh.name], 'manual')
        self.assertEqual(code, 10, result)
        fresh.rmdir()
        parked.rename(fresh)
        with self.assertRaises(core.NonReady):
            core.approve(self.activity, request['confirmation_token'])

    def test_unchanged_pending_preview_survives_repeated_preparation(self):
        fresh = self.activity / 'originals/unapproved.docx'
        fresh.write_bytes(b'Synthetic source without any accepted grant')
        request = core.preview_approval(self.activity, fresh.name)
        with patch.object(core, 'verify_model_assets', return_value=None):
            result, code = core.prepare(self.activity, [fresh.name], 'manual')
        self.assertEqual(code, 10, result)
        core.approve(self.activity, request['confirmation_token'])
        self.assertTrue(core.allowed(self.activity, fresh.name, core.fingerprint(fresh)))

    def test_confirmation_observation_cannot_revive_after_directory_restore(self):
        request = core.preview_approval(self.activity, self.source.name)
        self.source.rename(self.parked)
        self.source.mkdir()
        with self.assertRaises(core.NonReady):
            core.approve(self.activity, request['confirmation_token'])
        self.source.rmdir()
        self.parked.rename(self.source)
        with self.assertRaises(core.NonReady):
            core.approve(self.activity, request['confirmation_token'])

    def test_stale_preview_does_not_revoke_a_newer_confirmed_grant(self):
        old = core.preview_approval(self.activity, self.source.name)
        self.source.rename(self.parked)
        self.source.write_bytes(b'Different synthetic source with its own fresh consent')
        current = core.preview_approval(self.activity, self.source.name)
        core.approve(self.activity, current['confirmation_token'])
        accepted = core.read(self.permission)
        with self.assertRaises(core.NonReady):
            core.approve(self.activity, old['confirmation_token'])
        self.assertEqual(core.read(self.permission), accepted)

    def test_unscoped_discovery_revokes_directory_replacement(self):
        self.source.rename(self.parked)
        self.source.mkdir()
        with patch.object(core, 'verify_model_assets', return_value=None):
            with patch.object(core, 'worker', side_effect=core.Deferred('Synthetic extraction deferred')):
                result, code = core.prepare(self.activity, origin='manual')
        self.assertEqual(code, 10, result)
        self.assertTrue(core.read(self.permission).get('revoked', False))
        self.source.rmdir()
        self.parked.rename(self.source)
        self.assert_restored_requires_new_consent()

    def test_unscoped_unsafe_discovery_revokes_before_rejecting(self):
        self.source.rename(self.parked)
        self.source.hardlink_to(self.parked)
        with self.assertRaises(core.NonReady):
            core.prepare(self.activity, origin='manual')
        self.assertTrue(core.read(self.permission).get('revoked', False))
        self.source.unlink()
        self.parked.rename(self.source)
        self.assert_restored_requires_new_consent()


if __name__ == "__main__":
    unittest.main()
