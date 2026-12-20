"""Regression for Windows LibreOffice profiles nested beneath long stages."""

from functools import partial
from types import SimpleNamespace
from pathlib import Path
from urllib.parse import urlsplit, unquote
import shutil, subprocess, sys, tempfile, unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from copies import convert


class OfficeRender(unittest.TestCase):
    def test_long_worker_stage_uses_short_private_activity_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            activity = Path(directory) / "collection"
            stage = activity / ".runtime/staging" / ("x" * 32)
            stage.mkdir(parents=True)
            sink = convert.Sink(stage)
            seen = []

            try:
                with patch.object(
                    convert,
                    "subprocess",
                    SimpleNamespace(run=partial(
                        self.native_boundary, activity=activity, stage=stage, seen=seen
                    )),
                ):
                    convert.render_office(
                        ROOT / "tests/fixtures/chart-notes.pptx",
                        sink,
                        ROOT,
                        [(1, "Slide 1")],
                    )
                self.assertTrue(
                    sink.rendered, "Long staging profile prevents required visuals"
                )
                self.assertEqual(sink.limitations, [])
                self.assertEqual(len(seen), 1)
            finally:
                sink.finish()

    def native_boundary(self, command, activity, stage, seen, **kwargs):
        self.assertIn('-env:CrashDumpEnable=false', command)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(kwargs["text"])
        self.assertEqual(kwargs["timeout"], 120)
        uri = next(
            x.split("=", 1)[1]
            for x in command
            if x.startswith("-env:UserInstallation=")
        )
        path = unquote(urlsplit(uri).path)
        if sys.platform == "win32" and path.startswith("/"):
            path = path[1:]
        profile = Path(path)
        seen.append(profile)
        if profile.is_relative_to(stage):
            return subprocess.CompletedProcess(command, 0, "", "")
        self.assertTrue(
            profile.resolve().is_relative_to((activity / ".runtime").resolve())
        )
        self.assertTrue((profile / "user/registrymodifications.xcu").is_file())
        self.assertLess(len(str(profile)), len(str(stage / "temp/libreoffice-profile")))
        output = Path(command[command.index("--outdir") + 1])
        source = Path(command[-1])
        shutil.copyfile(
            ROOT / "tests/fixtures/digital.pdf", output / (source.stem + ".pdf")
        )
        return subprocess.CompletedProcess(
            command, 0, "synthetic boundary PDF produced", ""
        )


if __name__ == "__main__":
    unittest.main()
