"""Synthetic checks for readable export names, links and final text budgets."""

from pathlib import Path
import hashlib
import json
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "scripts"))

import human_export as export
from copies.chunks import encoding
from copies.store import NonReady


class HumanExport(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.activity = self.root / "activities" / "synthetic"
        self.bundle = self.activity / "ai" / "sources" / "synthetic" / "generation"
        (self.bundle / "assets").mkdir(parents=True)
        self.stage = self.root / ".runtime" / "human" / "stage"
        self.attempt = 0
        self.entry = {
            "path": "Synthetic.pdf",
            "sha256": "a" * 64,
            "profile": "synthetic-profile",
            "revision": 1,
            "status": "ready",
            "present": True,
            "bundle": self.bundle.relative_to(self.activity).as_posix(),
        }

    def fixture(self, texts):
        blocks = [
            {
                "id": f"block-{number}",
                "locator": f"Page {number}",
                "kind": "page",
                "text": text,
            }
            for number, text in enumerate(texts, 1)
        ]
        (self.bundle / "blocks.jsonl").write_text(
            "".join(json.dumps(block, ensure_ascii=False) + "\n" for block in blocks),
            encoding="utf-8",
        )
        manifest = {
            "schema": 1,
            "source_extension": ".pdf",
            "source_sha256": self.entry["sha256"],
            "profile": self.entry["profile"],
            "revision": 1,
            "result": {
                "complete": True,
                "limitations": [],
                "claim": "Synthetic test only",
            },
        }
        export.atomic(self.bundle / "manifest.json", manifest)
        self.entry["bundle_manifest_sha256"] = hashlib.sha256(
            (self.bundle / "manifest.json").read_bytes()
        ).hexdigest()
        (self.bundle / "result.json").write_text(
            json.dumps(manifest["result"]), encoding="utf-8"
        )
        (self.bundle / "feature-inventory.jsonl").write_text("", encoding="utf-8")
        (self.bundle / "chunks.jsonl").write_text("", encoding="utf-8")
        (self.bundle / "chunks.json").write_text(
            json.dumps({"encoding": "o200k_base"}), encoding="utf-8"
        )
        return blocks

    def run_export(
        self, *, label="Synthetic Book", token_limit=200000, historical=False
    ):
        # These cases isolate transformation. Engine bundle integrity is tested by
        # its own tests and by the facade's integration test using real prepare.
        self.attempt += 1
        self.stage = self.root / ".runtime" / "human" / f"stage-{self.attempt}"
        with patch.object(export, "bundle_ok", return_value=True):
            return export.export_book(
                self.root,
                self.activity,
                self.entry,
                self.stage,
                label,
                self.entry["path"],
                historical=historical,
                token_limit=token_limit,
            )

    def test_labels_are_windows_safe_and_collisions_are_case_insensitive(self):
        reserved = {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
        for raw in (
            "CON.pdf",
            "nul.txt.pdf",
            "LPT1.docx",
            'A<>:"/\\|?* book.pdf',
            "  ...  .pdf",
            "Book. .pdf",
            "🙂" * 240 + ".pdf",
        ):
            with self.subTest(raw=raw):
                label = export.clean_label(raw)
                self.assertTrue(label.strip())
                self.assertNotRegex(label, r'[<>:"/\\|?*\x00-\x1f]')
                self.assertEqual(label, label.rstrip(" ."))
                self.assertNotIn(label.split(".")[0].upper(), reserved)
                self.assertLessEqual(len(label), 120)
        used = []
        labels = []
        for raw in ("A.pdf", "a.pdf", "A?.pdf", "A*.pdf"):
            label = export.allocate_label(export.clean_label(raw), used)
            labels.append(label)
            used.append(label)
        self.assertEqual(len(labels), len({label.casefold() for label in labels}))
        self.assertEqual(
            export.allocate_label("A", ["a"]), export.allocate_label("A", ["a"])
        )

    def test_collision_label_can_actually_be_exported(self):
        self.fixture(["# Page 1\nSynthetic readable text.\n"])
        label = export.allocate_label("Book", ["book"])
        record = self.run_export(label=label)
        self.assertTrue((self.stage / record["parts"][0]["path"]).is_file())

    def test_percent_encoded_asset_names_become_real_readable_local_images(self):
        asset = self.bundle / "assets" / "page-00001" / "figure space (one).png"
        asset.parent.mkdir()
        asset.write_bytes(b"synthetic image bytes")
        self.fixture(
            [
                "# Page 1\n![Figure](../assets/page-00001/figure%20space%20%28one%29.png)\n"
            ]
        )
        record = self.run_export()
        images = list(self.stage.rglob("*.png"))
        self.assertEqual(len(images), 1)
        self.assertEqual(images[0].read_bytes(), asset.read_bytes())
        self.assertRegex(images[0].name, r"^Page 00001(?: - Image \d+)?\.png$")
        contents = [
            path
            for path in self.stage.glob("*.md")
            if path.name.startswith("Synthetic Book")
        ]
        self.assertEqual(len(contents), 1)
        text = contents[0].read_text(encoding="utf-8")
        self.assertNotIn("../assets/", text)
        self.assertNotIn(str(self.root), text)
        self.assertIn(images[0].name.replace(" ", "%20"), text)
        self.assertTrue(record["files"])
        for relative, digest in record["files"].items():
            self.assertEqual(
                hashlib.sha256((self.stage / relative).read_bytes()).hexdigest(), digest
            )

    def test_encoded_asset_traversal_and_missing_images_are_refused(self):
        (self.bundle / "outside.png").write_bytes(b"must not be exported")
        for link in (
            "../assets/%2e%2e/outside.png",
            "../assets/%2E%2E/outside.png",
            "../assets/missing.png",
        ):
            with self.subTest(link=link):
                self.fixture([f"# Page 1\n![Figure]({link})\n"])
                with self.assertRaises((NonReady, ValueError)):
                    self.run_export()
                self.assertFalse(list(self.stage.rglob("*.png")))

    def test_long_titles_final_token_limit_and_exact_transformed_body_reconstruction(
        self,
    ):
        (self.bundle / "assets" / "page-00001.png").write_bytes(b"synthetic image")
        texts = [
            "# Page 1\r\n![Figure](../assets/page-00001.png)\r\n"
            + ("Source café 漢字 🙂 <|endoftext|> and CRLF retained.\r\n" * 140),
            "# Page 2\n| A | B |\n" + ("| 0 | =A1 |\n" * 80),
        ]
        blocks = self.fixture(texts)
        label = export.clean_label(("A deliberately long title 漢字 🙂 " * 8) + ".pdf")
        record = self.run_export(label=label, token_limit=512, historical=True)
        index = [
            json.loads(line)
            for line in (self.stage / "Details" / "parts.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
        ]
        self.assertGreater(len(index), 2)
        self.assertEqual(
            [item["path"] for item in index], [item["path"] for item in record["parts"]]
        )
        reconstructed, complete_body = self.reconstruct_export_parts(blocks, index)
        expected = {
            block["id"]: block["text"].replace(
                "../assets/page-00001.png", "images/Page%2000001.png"
            )
            for block in blocks
        }
        self.assertEqual(reconstructed, expected)
        self.assertEqual("".join(complete_body), "".join(expected.values()))
        self.assertEqual(
            hashlib.sha256("".join(complete_body).encode("utf-8")).hexdigest(),
            record["transformed_body_sha256"],
        )
        notes = (self.stage / "Conversion Notes.md").read_text(encoding="utf-8")
        self.assertIn("historical", notes.lower())
        self.assertEqual(record["engine_profile"], "synthetic-profile")

    def reconstruct_export_parts(self, blocks, index):
        reconstructed = {block["id"]: "" for block in blocks}
        fragments = {
            item["id"]: item
            for item in (
                json.loads(line)
                for line in (self.stage / "Details" / "blocks.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            )
        }
        complete_body = []
        enc = encoding()
        for item in index:
            with (self.stage / item["path"]).open(
                encoding="utf-8", newline=""
            ) as stream:
                text = stream.read()
            count = len(enc.encode(text, disallowed_special=()))
            self.assertLessEqual(count, 512)
            self.assertEqual(count, item["tokens"])
            body = text[item["header_chars"] :]
            complete_body.append(body)
            for segment in item["segments"]:
                fragment = fragments[segment["block_id"]]
                original = fragment["original_block_id"]
                self.assertEqual(
                    len(reconstructed[original]),
                    fragment["original_text_start"] + segment["source_start"],
                )
                reconstructed[original] += body[
                    segment["chunk_start"] : segment["chunk_end"]
                ]
        return reconstructed, complete_body

    def test_split_parts_keep_each_image_reference_clickable(self):
        (self.bundle / "assets" / "page-00001.png").write_bytes(b"synthetic image")
        repeats = 160
        self.fixture(
            [
                "# Page 1\n"
                + ("words words words ![Figure](../assets/page-00001.png)\n" * repeats)
            ]
        )
        record = self.run_export(token_limit=512)
        links = []
        for item in record["parts"]:
            text = (self.stage / item["path"]).read_text(encoding="utf-8")
            links.extend(re.findall(r"!\[Figure\]\((images/[^)\n]+)\)", text))
        self.assertEqual(
            len(links),
            repeats,
            "A part boundary tore an image reference and made its local image link unusable",
        )

    def test_export_integrity_detects_manual_additions_and_changes(self):
        self.fixture(["# Page 1\nText for integrity check.\n"])
        record = self.run_export()
        self.assertTrue(export.export_matches(self.root, self.stage, record))
        added = self.stage / "My notes.txt"
        added.write_text(
            "Owner-added notes must prevent replacement.", encoding="utf-8"
        )
        self.assertFalse(export.export_matches(self.root, self.stage, record))
        added.unlink()
        part = self.stage / record["parts"][0]["path"]
        part.write_text(
            part.read_text(encoding="utf-8") + "\nOwner correction.\n", encoding="utf-8"
        )
        self.assertFalse(export.export_matches(self.root, self.stage, record))

    def test_workbook_canonical_cells_inventory_and_limitations_travel_with_export(
        self,
    ):
        self.entry["path"] = "Budget.xlsx"
        self.fixture(
            ["# Sheet Forecast\nA1 formula =SUM(B1:B2); cached/unverified 42\n"]
        )
        cells = b'{"record":"cell","sheet":"Forecast","address":"A1","formula":"=SUM(B1:B2)","recorded_value":"42","result_status":"cached/unverified"}\n'
        (self.bundle / "cells.jsonl").write_bytes(cells)
        inventory = b'{"locator":"Sheet Hidden","kind":"hidden-sheet","disposition":"excluded"}\n'
        (self.bundle / "feature-inventory.jsonl").write_bytes(inventory)
        record = self.run_export(label="Budget")
        self.assertEqual((self.stage / "Workbook Cells.jsonl").read_bytes(), cells)
        self.assertEqual(
            (self.stage / "Details/Content Inventory.jsonl").read_bytes(), inventory
        )
        self.assertEqual(
            (self.stage / "Details/Extraction Result.json").read_bytes(),
            (self.bundle / "result.json").read_bytes(),
        )
        notes = (self.stage / "Conversion Notes.md").read_text(encoding="utf-8")
        self.assertIn("Workbook%20Cells.jsonl", notes)
        self.assertIn("not freshly recalculated", notes)
        self.assertIn("Format: XLSX", notes)
        self.assertNotIn("Original PDF:", notes)
        self.assertEqual(record["source_extension"], ".xlsx")
        self.assertTrue(export.export_matches(self.root, self.stage, record))
        (self.stage / "Workbook Cells.jsonl").write_bytes(cells + b"owner notes")
        self.assertFalse(export.export_matches(self.root, self.stage, record))

    def test_workbook_missing_canonical_cells_refuses_export(self):
        self.entry["path"] = "Budget.xlsx"
        self.fixture(["# Sheet Forecast\nSome worksheet content\n"])
        with self.assertRaisesRegex(NonReady, "canonical cell data is missing"):
            self.run_export(label="Budget")


if __name__ == "__main__":
    unittest.main()
