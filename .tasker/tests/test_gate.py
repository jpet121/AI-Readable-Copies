from pathlib import Path
import sys, subprocess

sys.path.insert(0, str(Path(__file__).parent))
from test_controls import ControlFixture, ROOT


class Gate(ControlFixture):
    def test_non_ready_permission_never_launches_consumer(self):
        a = self.activity(10)
        marker = a / ".runtime/consumer-ran"
        command = [
            sys.executable,
            "-B",
            str(ROOT / "scripts/with_ready.py"),
            "--activity",
            str(a),
            "--",
            sys.executable,
            "-c",
            "from pathlib import Path; Path('.runtime/consumer-ran').write_text('ran')",
        ]
        r = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", timeout=30
        )
        self.assertEqual(r.returncode, 10, r.stdout + r.stderr)
        self.assertFalse(marker.exists())

    def test_ready_consumer_receives_and_reads_pinned_catalog(self):
        a = self.activity()
        code = "import os,json;from pathlib import Path;c=json.loads(Path(os.environ['COPIES_TASK_CONTEXT']).read_text());assert c['ready'];assert c['catalog']['index']==os.environ['COPIES_PINNED_INDEX'];print(Path(os.environ['COPIES_PINNED_INDEX']).read_text()[:21])"
        r = subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "scripts/with_ready.py"),
                "--activity",
                str(a),
                "--",
                sys.executable,
                "-c",
                code,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Activity file index", r.stdout)
