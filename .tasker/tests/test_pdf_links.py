from pathlib import Path
import unittest, tempfile, sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies.convert import relocate_pdf_images
from copies.store import NonReady


class PdfLinks(unittest.TestCase):
    def test_staging_file_uri_becomes_bundle_relative_and_missing_image_is_non_ready(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            stage = Path(directory)
            (stage / "assets").mkdir()
            (stage / "temp").mkdir()
            asset = stage / "assets/figure space.png"
            asset.write_bytes(b"fixture")
            self.assertEqual(
                relocate_pdf_images(
                    "![Figure](" + asset.as_uri() + ")", stage / "temp/page.md", stage
                ),
                "![Figure](../assets/figure%20space.png)",
            )
            asset.unlink()
            with self.assertRaises(NonReady):
                relocate_pdf_images(
                    "![Figure](" + asset.as_uri() + ")", stage / "temp/page.md", stage
                )
