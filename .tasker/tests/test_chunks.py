import unittest, tempfile, json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies.chunks import make_chunks, encoding


class Chunks(unittest.TestCase):
    def test_resume_rejects_cursor_past_committed_text(self):
        from unittest.mock import patch
        from copies import chunks

        def interrupt(*args):
            replace(*args)
            raise InterruptedError

        replace = chunks.replace_checkpoint
        for field in ("resume_line", "resume_char"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / "blocks"
                source.write_text(json.dumps(dict(id=1, locator={}, text="a" * 4000)) + "\n")
                args = source, root / "chunks", 200
                with patch.object(chunks, "replace_checkpoint", interrupt):
                    with self.assertRaises(InterruptedError):
                        make_chunks(*args)
                progress = root / "chunks-progress.json"
                state = json.loads(progress.read_text())
                state[field] += 1 if field == "resume_char" else source.stat().st_size
                progress.write_text(json.dumps(state))
                with self.assertRaisesRegex(ValueError, "resume position"):
                    make_chunks(*args)

    def test_unicode_source_reconstructs_exactly_and_all_parts_obey_actual_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            blocks = [
                {
                    "id": "p1",
                    "locator": "page 1",
                    "text": "# Page 1\n" + ("Hello 漢字 café 🙂 <|endoftext|>\n" * 200),
                    "kind": "paragraph",
                },
                {
                    "id": "tbl",
                    "locator": "Sheet A!A1:C4",
                    "text": "| A | B | C |\n" + ("| 0 | blank | =A1 |\n" * 100),
                    "kind": "table",
                },
            ]
            chunks = self.check_unicode_parts(root, blocks)
            self.assertTrue(any(s["continued"] for c in chunks for s in c["segments"]))

    def check_unicode_parts(self, root, blocks):
        p = root / "blocks.jsonl"
        p.write_text(
            "".join(json.dumps(b, ensure_ascii=False) + "\n" for b in blocks),
            encoding="utf-8",
        )
        result = make_chunks(p, root / "chunks", 200)
        reconstructed = {b["id"]: "" for b in blocks}
        enc = encoding()
        chunks = [
            json.loads(line)
            for line in (root / result["index_path"])
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertGreater(result["chunk_count"], 2)
        for c in chunks:
            s = (root / c["path"]).read_text(encoding="utf-8")
            self.assertLessEqual(len(enc.encode(s, disallowed_special=())), 200)
            body = s[c["header_chars"] :]
            for seg in c["segments"]:
                reconstructed[seg["block_id"]] += body[
                    seg["chunk_start"] : seg["chunk_end"]
                ]
        self.assertEqual(reconstructed, {b["id"]: b["text"] for b in blocks})
        return chunks


if __name__ == "__main__":
    unittest.main()
