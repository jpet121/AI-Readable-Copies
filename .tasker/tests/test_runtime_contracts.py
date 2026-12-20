"""Verify installed prerequisite selection using synthetic content-free files."""
from pathlib import Path
import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from copies import store


class RuntimeContracts(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows command files")
    def test_buttons_without_py_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scripts = root / ".tasker" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "launch.py").write_text("import sys; print(sys.argv[1:]); sys.exit(7)")
            env = dict(os.environ, PATH=str(Path(sys.executable).parent))
            for name, mode in (("Convert.cmd", "convert"), ("Clean Batch.cmd", "clean")):
                (root / name).write_bytes((ROOT.parent / name).read_bytes())
                result = subprocess.run([env["COMSPEC"], "/d", "/c", "call", name],
                                        cwd=root, env=env, text=True, input="\n", capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 7, result.stdout + result.stderr)
                self.assertIn(str([mode, "--interactive"]), result.stdout)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.program = self.root / 'program'
        self.assets = self.root / 'assets'
        package = self.program / 'src/copies'
        package.mkdir(parents=True)
        self.python = self.assets / ('.venv/Scripts/python.exe' if os.name == 'nt' else '.venv/bin/python')
        self.models = self.assets / 'models'
        self.renderer = self.root / 'renderer/soffice.com'
        for path in (self.python, self.models / 'MANIFEST.json', self.renderer):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'Synthetic content-free installed prerequisite')
        self.value = {'schema': 1, 'asset_root': str(self.assets), 'python': str(self.python),
            'model_root': str(self.models), 'renderer': str(self.renderer),
            'python_sha256': store.digest_file(self.python),
            'model_manifest_sha256': store.digest_file(self.models / 'MANIFEST.json'),
            'renderer_sha256': store.digest_file(self.renderer)}
        self.pointer = self.program / 'runtime.json'
        patcher = patch.object(store, '__file__', str(package / 'store.py'))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_legacy_default_and_verified_external_prerequisites(self):
        self.assertEqual(store.validated_runtime_settings()['asset_root'], self.program)
        self.pointer.write_text(json.dumps(self.value), encoding='utf-8')
        selected = store.validated_runtime_settings()
        self.assertEqual(selected['python'], self.python)
        self.assertEqual(selected['model_root'], self.models)
        self.assertEqual(selected['renderer'], self.renderer)

    def test_malformed_pointer_reports_setup_action(self):
        cases = ([], None, {}, {**self.value, 'python': None},
                 {**self.value, 'asset_root': 1}, {**self.value, 'renderer_sha256': False})
        for value in cases:
            with self.subTest(value=value):
                self.pointer.write_text(json.dumps(value), encoding='utf-8')
                with self.assertRaisesRegex(store.NonReady, 'run deliberate setup again'):
                    store.validated_runtime_settings()
        self.pointer.write_text('{malformed', encoding='utf-8')
        with self.assertRaisesRegex(store.NonReady, 'run deliberate setup again'):
            store.validated_runtime_settings()

    def test_changed_or_aliased_binary_is_refused_without_rewriting_pointer(self):
        self.pointer.write_text(json.dumps(self.value), encoding='utf-8')
        before = self.pointer.read_bytes()
        self.renderer.write_bytes(b'Changed installed prerequisite')
        with self.assertRaisesRegex(store.NonReady, 'identity changed'):
            store.validated_runtime_settings()
        self.renderer.write_bytes(b'Synthetic content-free installed prerequisite')
        os.link(self.renderer, self.root / 'renderer-alias')
        with self.assertRaisesRegex(store.NonReady, 'unavailable or aliased'):
            store.validated_runtime_settings()
        self.assertEqual(self.pointer.read_bytes(), before)

    def test_renderer_directory_alias_is_refused_without_rewriting_pointer(self):
        alias = self.root / 'renderer-directory-alias'
        if os.name == 'nt':
            result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(alias),
                str(self.renderer.parent)], capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            alias.symlink_to(self.renderer.parent, target_is_directory=True)
        self.value['renderer'] = str(alias / self.renderer.name)
        self.pointer.write_text(json.dumps(self.value), encoding='utf-8')
        before = self.pointer.read_bytes()
        with self.assertRaisesRegex(store.NonReady, 'alias or unsupported reparse'):
            store.validated_runtime_settings()
        self.assertEqual(self.pointer.read_bytes(), before)

    def test_foreign_runtime_guides_setup_without_starting_consumer(self):
        self.value['asset_root'] = '/opt/assets' if os.name == 'nt' else r'C:\assets'
        before = json.dumps(self.value).encode()
        self.pointer.write_bytes(before)
        with patch.object(sys, 'path', sys.path.copy()):
            launch = runpy.run_path(str(ROOT / 'scripts/launch.py'))['launch']
        with patch.dict(launch.__globals__, PROGRAM=self.program), patch.object(subprocess, 'run') as run:
            for mode in ('convert', 'engine', 'ready', 'clean'):
                with self.subTest(mode=mode), patch('builtins.print') as output:
                    self.assertEqual(launch([mode]), 20)
                    run.assert_not_called()
                    self.assertEqual(self.pointer.read_bytes(), before)
                    message = output.call_args.args[0]
                    self.assertIn('Invalid installed runtime path', message)
                    self.assertIn('.tasker/docs/SETUP.md', message)
