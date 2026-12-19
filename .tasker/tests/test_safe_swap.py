import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies import store


class SafeSwap(unittest.TestCase):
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
                        self.skipTest(str(error))
                return allowed

            with patch.object(store, "component_allowed", substitute):
                with self.assertRaisesRegex(store.NonReady, "Linked or unsupported"):
                    store.safe(root, item)
