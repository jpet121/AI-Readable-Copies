import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies import store


class SafeSwap(unittest.TestCase):
    def test_long_checkpoint_name_never_extends_temporary_path(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ("a" * 180 + ".json")
            with patch.object(store, "replace_checkpoint", wraps=store.replace_checkpoint) as publish:
                store.atomic(path, {"ok": True})
            temporary, target = publish.call_args.args
            self.assertEqual(temporary.parent, target.parent)
            self.assertLess(len(temporary.name), len(path.name))
            self.assertEqual(store.read(path), {"ok": True})

    def test_link_substituted_after_component_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            item = root / "item"
            other = root / "other"
            item.touch()
            other.touch()
            check = store.component_allowed

            def substitute(path, **kwargs):
                allowed = check(path, **kwargs)
                if path == item:
                    item.unlink()
                    try:
                        item.symlink_to(other)
                    except OSError as error:
                        if getattr(error, "winerror", None) != 1314:
                            raise
                        other.unlink()
                        other.mkdir()
                        subprocess.run(["cmd", "/d", "/c", "mklink", "/J", str(item), str(other)], check=True)
                return allowed

            with patch.object(store, "component_allowed", substitute):
                with self.assertRaisesRegex(store.NonReady, "Linked or unsupported"):
                    store.safe(root, item)
