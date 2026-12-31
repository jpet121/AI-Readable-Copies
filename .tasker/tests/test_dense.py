"""A large batch of short cells should not require a full recount per cell."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies import chunks


class Dense(unittest.TestCase):
    def test_many_cells(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "blocks"
            rows = [dict(id=i, locator=f"B{i}", text=f"Account {i}: 0.1250 USD\n") for i in range(1100)]
            source.write_text("".join(json.dumps(x) + "\n" for x in rows))
            with patch.object(chunks.Writer, "count", autospec=True, side_effect=chunks.Writer.count) as count:
                chunks.make_chunks(source, root / "chunks", 12000)
            parts = list(map(json.loads, (root / "chunks.jsonl").read_text().splitlines()))
            recovered = []
            for part in parts:
                text = (root / part["path"]).read_text(encoding="utf8")
                self.assertLessEqual(len(chunks.encoding().encode_ordinary(text)), 12000)
                recovered.append(text[part["header_chars"]:])
            self.assertEqual("".join(recovered), "".join(r["text"] for r in rows))
            self.assertLessEqual(count.call_count, 4 * len(parts))

    def test_export_many_cells(self):
        from io import StringIO
        from unittest.mock import Mock
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from human_export import Export

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = Export(root, root, "Test", 12000)
            job.encoder = Mock(wraps=job.encoder)
            index = StringIO()
            texts = [f"Account {i}: 0.1250 USD\n" for i in range(1100)]
            for i, text in enumerate(texts):
                job.add(dict(id=i, locator=f"B{i}", kind="cell", text=text), index)
            job.commit(index)
            bodies = [(root / part["path"]).read_text()[len(job.header):] for part in job.parts]
            self.assertEqual("".join(bodies), "".join(texts))
            self.assertLessEqual(job.encoder.encode_ordinary.call_count, 4 * len(job.parts))
