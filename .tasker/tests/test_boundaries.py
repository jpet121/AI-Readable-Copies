"""Numeric boundaries must survive XML extraction."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from copies import office


def node(prefix, body):
    return ET.fromstring(f'<{prefix}:root xmlns:{prefix}="{office.NS[prefix]}">{body}</{prefix}:root>')[0]


class Boundaries(unittest.TestCase):
    def test_word_cell(self):
        table = node("w", "<w:tbl><w:tr><w:tc><w:p><w:t>31</w:t></w:p>"
                     "<w:p><w:t>67</w:t><w:cr/><w:t>4</w:t></w:p></w:tc></w:tr></w:tbl>")
        self.assertIn("31<br>67<br>4", office.word_text(table, None, None, ""))

    def test_slide(self):
        slide = node("a", "<a:body><a:p><a:t>31</a:t><a:br/><a:t>67</a:t></a:p>"
                     "<a:tbl><a:tr><a:tc><a:p><a:t>A|B</a:t></a:p>"
                     "<a:p><a:t>4</a:t></a:p></a:tc></a:tr></a:tbl></a:body>")
        sink = Mock()
        with patch.object(office, "xml", return_value=slide):
            office.slide_content(Mock(namelist=lambda: []), "slide", sink, "Slide 1")
        self.assertIn("## Slide 1", sink.emit.call_args_list[0].args[1])
        self.assertIn(r"A\|B<br>4", sink.emit.call_args_list[2].args[1])
        self.assertIn("31\n67", sink.emit.call_args_list[1].args[1])

    def test_excel_pronunciation_is_not_a_value(self):
        cell = node("s", "<s:si><s:r><s:t>東京</s:t></s:r><s:rPh sb='0' eb='2'>"
                    "<s:t>とうきょう</s:t></s:rPh></s:si>")
        self.assertEqual(office.rich_text(cell), "東京")
