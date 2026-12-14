from pathlib import Path
import unittest, tempfile, subprocess, sys, json, time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from copies.chunks import make_chunks, write_master
from copies.convert import Sink


class Resume(unittest.TestCase):
    def test_page_checkpoint_has_one_authority_and_preserves_prior_page(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            s = Sink(root, resume_pages=True)
            s.event("Page 1", "text", "included", "known page")
            s.emit("Page 1", "FIRST PAGE\n", "page")
            s.finish()
            s = Sink(root, resume_pages=True)
            self.assertEqual(s.saved["last_locator"], "Page 1")
            s.event("Page 2", "text", "included", "known page")
            s.emit("Page 2", "SECOND PAGE\n", "page")
            s.finish()
            blocks = [
                json.loads(x) for x in (root / "blocks.jsonl").read_text().splitlines()
            ]
            self.assertEqual(
                [b["text"] for b in blocks], ["FIRST PAGE\n", "SECOND PAGE\n"]
            )
            self.assertEqual(
                len((root / "feature-inventory.jsonl").read_text().splitlines()), 2
            )

    def test_killed_chunk_process_resumes_without_loss_or_rewriting_committed_first_part(
        self,
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "blocks.jsonl"
            with source.open("w", encoding="utf-8") as f:
                for i in range(1000):
                    f.write(
                        json.dumps(
                            {
                                "id": str(i),
                                "locator": f"page {i}",
                                "text": "text 漢字 café data\n" * 50,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            summary = self.resume_interrupted_chunks(root, source)
            actual = []
            with (root / "chunks.jsonl").open() as f:
                for line in f:
                    c = json.loads(line)
                    value = (root / c["path"]).read_bytes().decode()
                    actual.append(value[c["header_chars"] :])
                    self.assertLessEqual(c["tokens"], 200)
            expected = "".join(
                json.loads(line)["text"]
                for line in source.read_text(encoding="utf-8").splitlines()
            )
            self.assertEqual("".join(actual), expected)
            self.assertEqual(len(actual), summary["chunk_count"])
            write_master(root, "synthetic.pdf", summary, [])
            self.assertTrue((root / "index/00001.md").exists())
            self.assertIn("Part index 1", (root / "content.md").read_text())
            self.assertLess((root / "content.md").stat().st_size, 20_000)

    def resume_interrupted_chunks(self, root, source):
        code = "import sys;sys.path.insert(0,sys.argv[1]);from copies.chunks import make_chunks;make_chunks(sys.argv[2],sys.argv[3],200)"
        p = subprocess.Popen(
            [
                sys.executable,
                "-B",
                "-c",
                code,
                str(ROOT / "src"),
                str(source),
                str(root / "chunks"),
            ]
        )
        deadline = time.monotonic() + 10
        progress = root / "chunks-progress.json"
        while (
            not progress.exists() and p.poll() is None and time.monotonic() < deadline
        ):
            time.sleep(0.005)
        self.assertTrue(progress.exists())
        p.kill()
        p.wait()
        first = (root / "chunks/00001.md").read_bytes()
        summary = make_chunks(source, root / "chunks", 200)
        self.assertEqual(first, (root / "chunks/00001.md").read_bytes())
        return summary

    def test_chunk_ceiling_cannot_be_raised_and_oversized_records_fail_with_action(
        self,
    ):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            p = root / "blocks.jsonl"
            p.write_text(
                json.dumps({"id": "x", "locator": "page 1", "text": "x" * 1_100_000})
                + "\n"
            )
            with self.assertRaisesRegex(ValueError, "between 32 and 200,000"):
                make_chunks(p, root / "chunks", 200001)
            with self.assertRaisesRegex(
                ValueError, "producer must emit located continuations"
            ):
                make_chunks(p, root / "chunks", 200000)


if __name__ == "__main__":
    unittest.main()
