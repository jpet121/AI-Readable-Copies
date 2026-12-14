"""Source-derived negative cases and ordinary format neighbors."""
from pathlib import Path
from unittest.mock import patch
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from lxml import etree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from copies import convert

REL = 'http://schemas.openxmlformats.org/package/2006/relationships'


class FormatContracts(unittest.TestCase):
    def package(self, fixture, destination, transform):
        with zipfile.ZipFile(ROOT / 'tests/fixtures' / fixture) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        transform(members)
        with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, value in members.items():
                archive.writestr(name, value)
        return destination

    def extract(self, source, stage):
        stage.mkdir()
        request = stage / 'request.json'
        request.write_text(json.dumps({
            'source': str(source), 'stage': str(stage), 'root': str(ROOT),
            'source_name': source.name,
            'config': {'chunk_max_tokens': 200000, 'encoding': 'o200k_base'},
        }), encoding='utf-8')
        result = convert.run(request)
        blocks = [json.loads(line) for line in (stage / 'blocks.jsonl').read_text(encoding='utf-8').splitlines()]
        inventory = [json.loads(line) for line in (stage / 'feature-inventory.jsonl').read_text(encoding='utf-8').splitlines()]
        return result, ''.join(block['text'] for block in blocks), inventory

    def hidden_shape(self, members):
        slide = ET.fromstring(members['ppt/slides/slide1.xml'])
        shape = slide.find('.//' + convert.tag('p', 'sp'))
        shape.find('.//' + convert.tag('p', 'cNvPr')).set('hidden', '1')
        shape.find('.//' + convert.tag('a', 't')).text = 'EXCLUDED_HIDDEN_SENTINEL'
        members['ppt/slides/slide1.xml'] = ET.tostring(slide)

    def note_images(self, members):
        with zipfile.ZipFile(ROOT / 'tests/fixtures/visual.docx') as archive:
            drawing = ET.fromstring(archive.read('word/document.xml')).find('.//' + convert.tag('w', 'drawing'))
            members['word/media/note.png'] = archive.read('word/media/image1.png')
        drawing.find('.//' + convert.tag('a', 'blip')).set(convert.tag('r', 'embed'), 'rPic')
        document = ET.fromstring(members['word/document.xml'])
        body = document.find(convert.tag('w', 'body'))
        paragraph = ET.Element(convert.tag('w', 'p'))
        body.insert(len(body) - 1, paragraph)
        relationships = ET.fromstring(members['word/_rels/document.xml.rels'])
        types = ET.fromstring(members['[Content_Types].xml'])
        ET.SubElement(types, '{http://schemas.openxmlformats.org/package/2006/content-types}Default',
                      Extension='png', ContentType='image/png')
        for part, element in [('footnotes', 'footnote'), ('comments', 'comment')]:
            root = ET.Element(convert.tag('w', part))
            note = ET.SubElement(root, convert.tag('w', element))
            note.set(convert.tag('w', 'id'), '1')
            run = ET.SubElement(ET.SubElement(note, convert.tag('w', 'p')), convert.tag('w', 'r'))
            ET.SubElement(run, convert.tag('w', 't')).text = part.upper() + '_TEXT'
            run.append(copy.deepcopy(drawing))
            members['word/' + part + '.xml'] = ET.tostring(root)
            rels = ET.Element('{' + REL + '}Relationships')
            ET.SubElement(rels, '{' + REL + '}Relationship', Id='rPic', Type=convert.NS['r'] + '/image', Target='media/note.png')
            members['word/_rels/' + part + '.xml.rels'] = ET.tostring(rels)
            reference = 'footnoteReference' if part == 'footnotes' else 'commentReference'
            ET.SubElement(ET.SubElement(paragraph, convert.tag('w', 'r')), convert.tag('w', reference)).set(convert.tag('w', 'id'), '1')
            ET.SubElement(relationships, '{' + REL + '}Relationship', Id='rProbe' + part, Type=convert.NS['r'] + '/' + part, Target=part + '.xml')
            ET.SubElement(types, '{http://schemas.openxmlformats.org/package/2006/content-types}Override',
                          PartName='/word/' + part + '.xml',
                          ContentType='application/vnd.openxmlformats-officedocument.wordprocessingml.' + part + '+xml')
        members['word/document.xml'] = ET.tostring(document)
        members['word/_rels/document.xml.rels'] = ET.tostring(relationships)
        members['[Content_Types].xml'] = ET.tostring(types)

    def empty_data_table(self, members):
        sheet = ET.fromstring(members['xl/worksheets/sheet1.xml'])
        master = sheet.find('.//' + convert.tag('s', 'c') + '[@r="A1"]/' + convert.tag('s', 'f'))
        master.attrib.clear()
        formula = sheet.find('.//' + convert.tag('s', 'c') + '[@r="A2"]/' + convert.tag('s', 'f'))
        formula.text = None
        formula.attrib.clear()
        formula.attrib.update({'t': 'dataTable', 'ref': 'A2:B4', 'r1': 'B1'})
        members['xl/worksheets/sheet1.xml'] = ET.tostring(sheet)

    def presentation_picture(self, members):
        with zipfile.ZipFile(ROOT / 'tests/fixtures/visual-hidden.pptx') as archive:
            picture = ET.fromstring(archive.read('ppt/slides/slide1.xml')).find('.//' + convert.tag('p', 'pic'))
            image = archive.read('ppt/media/image1.png')
        picture.find('.//' + convert.tag('p', 'cNvPr')).set('id', '91')
        picture.find('.//' + convert.tag('p', 'cNvPr')).set('name', 'Visible Notes Evidence Image')
        picture.find('.//' + convert.tag('a', 'blip')).set(convert.tag('r', 'embed'), 'rNoteImage')
        notes = ET.fromstring(members['ppt/notesSlides/notesSlide1.xml'])
        notes.find('.//' + convert.tag('p', 'spTree')).append(picture)
        members['ppt/notesSlides/notesSlide1.xml'] = ET.tostring(notes)
        relationships = ET.fromstring(members['ppt/notesSlides/_rels/notesSlide1.xml.rels'])
        ET.SubElement(relationships, '{' + REL + '}Relationship', Id='rNoteImage',
                      Type=convert.NS['r'] + '/image', Target='../media/notes-evidence.png')
        members['ppt/notesSlides/_rels/notesSlide1.xml.rels'] = ET.tostring(relationships)
        members['ppt/media/notes-evidence.png'] = image
        types = ET.fromstring(members['[Content_Types].xml'])
        ET.SubElement(types, '{http://schemas.openxmlformats.org/package/2006/content-types}Default',
                      Extension='png', ContentType='image/png')
        members['[Content_Types].xml'] = ET.tostring(types)

    def presentation_output(self, source, stage):
        stage.mkdir()
        sink = convert.Sink(stage)
        try:
            with zipfile.ZipFile(source) as archive:
                convert.presentation(archive, sink)
        finally:
            sink.finish()
        blocks = [json.loads(line) for line in (stage / 'blocks.jsonl').read_text(encoding='utf-8').splitlines()]
        inventory = [json.loads(line) for line in (stage / 'feature-inventory.jsonl').read_text(encoding='utf-8').splitlines()]
        return ''.join(block['text'] for block in blocks), inventory, sink.limitations

    def test_speaker_note_picture_keeps_exact_asset_locator_text_and_source(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('chart-notes.pptx', base / 'notes.pptx', self.presentation_picture)
            before = hashlib.sha256(source.read_bytes()).hexdigest()
            text, inventory, limitations = self.presentation_output(source, base / 'stage')
            with zipfile.ZipFile(source) as archive:
                expected = archive.read('ppt/media/notes-evidence.png')
            images = list((base / 'stage/assets').iterdir())
            self.assertEqual(len(images), 1)
            self.assertEqual(hashlib.sha256(images[0].read_bytes()).digest(), hashlib.sha256(expected).digest())
            self.assertIn('Speaker note: Q2 is twice Q1.', text)
            self.assertIn('../assets/' + images[0].name, text)
            self.assertTrue(any(row['kind'] == 'image' and row['locator'] == 'Slide 1 speaker notes'
                                and row['disposition'] == 'included' for row in inventory))
            self.assertEqual(limitations, [])
            self.assertEqual(before, hashlib.sha256(source.read_bytes()).hexdigest())

    def test_body_and_note_pictures_keep_both_source_context_links(self):
        def both_pictures(members):
            self.presentation_picture(members)
            notes = ET.fromstring(members['ppt/notesSlides/notesSlide1.xml'])
            picture = copy.deepcopy(notes.find('.//' + convert.tag('p', 'pic')))
            slide = ET.fromstring(members['ppt/slides/slide1.xml'])
            slide.find('.//' + convert.tag('p', 'spTree')).append(picture)
            members['ppt/slides/slide1.xml'] = ET.tostring(slide)
            relationships = ET.fromstring(members['ppt/slides/_rels/slide1.xml.rels'])
            ET.SubElement(relationships, '{' + REL + '}Relationship', Id='rNoteImage',
                          Type=convert.NS['r'] + '/image', Target='../media/notes-evidence.png')
            members['ppt/slides/_rels/slide1.xml.rels'] = ET.tostring(relationships)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('chart-notes.pptx', base / 'both.pptx', both_pictures)
            text, inventory, limitations = self.presentation_output(source, base / 'stage')
            self.assertEqual(text.count('../assets/asset-'), 2)
            self.assertEqual(len(list((base / 'stage/assets').iterdir())), 1)
            self.assertEqual({row['locator'] for row in inventory if row['kind'] == 'image'},
                             {'Slide 1', 'Slide 1 speaker notes'})
            self.assertEqual(limitations, [])

    def test_missing_and_external_note_image_relationships_are_located_nonready(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for mode in ('missing', 'external'):
                with self.subTest(mode=mode):
                    def unavailable_picture(members):
                        self.presentation_picture(members)
                        path = 'ppt/notesSlides/_rels/notesSlide1.xml.rels'
                        relationships = ET.fromstring(members[path])
                        image = relationships.find('./{' + REL + '}Relationship[@Id="rNoteImage"]')
                        if mode == 'missing':
                            relationships.remove(image)
                        else:
                            image.set('TargetMode', 'External')
                            image.set('Target', 'https://example.invalid/private-notes.png')
                        members[path] = ET.tostring(relationships)
                    source = self.package('chart-notes.pptx', base / (mode + '.pptx'), unavailable_picture)
                    text, inventory, limitations = self.presentation_output(source, base / mode)
                    self.assertTrue(limitations, mode)
                    self.assertTrue(any(row['kind'] == 'image' and row['disposition'] == 'unsupported'
                                        and row['locator'] == 'Slide 1 speaker notes' for row in inventory), mode)
                    self.assertIn('Speaker note: Q2 is twice Q1.', text)
                    self.assertEqual(list((base / mode / 'assets').iterdir()), [])

    def test_hidden_note_picture_is_excluded_and_inventoried(self):
        def hidden_picture(members):
            self.presentation_picture(members)
            path = 'ppt/notesSlides/notesSlide1.xml'
            notes = ET.fromstring(members[path])
            notes.find('.//' + convert.tag('p', 'pic') + '//' + convert.tag('p', 'cNvPr')).set('hidden', '1')
            members[path] = ET.tostring(notes)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('chart-notes.pptx', base / 'hidden-notes.pptx', hidden_picture)
            text, inventory, limitations = self.presentation_output(source, base / 'stage')
            self.assertEqual(list((base / 'stage/assets').iterdir()), [])
            self.assertNotIn('../assets/asset-', text)
            self.assertTrue(any(row['kind'] == 'hidden-object' and row['disposition'] == 'excluded'
                                and row['locator'].startswith('Slide 1 speaker notes') for row in inventory))
            self.assertIn('Speaker note: Q2 is twice Q1.', text)
            self.assertEqual(limitations, [])

    def test_ordinary_speaker_notes_remain_text_without_invented_assets(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = ROOT / 'tests/fixtures/chart-notes.pptx'
            text, inventory, limitations = self.presentation_output(source, base / 'stage')
            self.assertEqual(text.count('Speaker note: Q2 is twice Q1.'), 1)
            self.assertEqual(list((base / 'stage/assets').iterdir()), [])
            self.assertFalse(any(row['kind'] == 'image' for row in inventory))
            self.assertEqual(limitations, [])

    def test_note_chart_requires_located_review_instead_of_slide_render_claims(self):
        def note_chart(members):
            slide = ET.fromstring(members['ppt/slides/slide1.xml'])
            chart = copy.deepcopy(slide.find('.//' + convert.tag('p', 'graphicFrame')))
            chart.find('.//' + convert.tag('p', 'cNvPr')).set('id', '92')
            chart.find('.//' + convert.tag('c', 'chart')).set(convert.tag('r', 'id'), 'rNoteChart')
            notes = ET.fromstring(members['ppt/notesSlides/notesSlide1.xml'])
            notes.find('.//' + convert.tag('p', 'spTree')).append(chart)
            members['ppt/notesSlides/notesSlide1.xml'] = ET.tostring(notes)
            path = 'ppt/notesSlides/_rels/notesSlide1.xml.rels'
            relationships = ET.fromstring(members[path])
            ET.SubElement(relationships, '{' + REL + '}Relationship', Id='rNoteChart',
                          Type=convert.NS['r'] + '/chart', Target='../charts/chart1.xml')
            members[path] = ET.tostring(relationships)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('chart-notes.pptx', base / 'note-chart.pptx', note_chart)
            text, inventory, limitations = self.presentation_output(source, base / 'stage')
            self.assertTrue(limitations)
            self.assertTrue(any(row['kind'] == 'visual-render' and row['disposition'] == 'unsupported'
                                and row['locator'] == 'Slide 1 speaker notes' for row in inventory))
            self.assertIn('Speaker note: Q2 is twice Q1.', text)

    def test_notes_slide_preview_picture_retains_exclusion_policy(self):
        def preview_picture(members):
            self.presentation_picture(members)
            path = 'ppt/notesSlides/notesSlide1.xml'
            notes = ET.fromstring(members[path])
            picture = notes.find('.//' + convert.tag('p', 'pic'))
            properties = picture.find('./' + convert.tag('p', 'nvPicPr') + '/' + convert.tag('p', 'nvPr'))
            ET.SubElement(properties, convert.tag('p', 'ph'), type='sldImg')
            members[path] = ET.tostring(notes)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('chart-notes.pptx', base / 'preview.pptx', preview_picture)
            text, inventory, limitations = self.presentation_output(source, base / 'stage')
            self.assertEqual(list((base / 'stage/assets').iterdir()), [])
            self.assertNotIn('../assets/asset-', text)
            self.assertTrue(any(row['kind'] == 'notes-placeholder' and row['disposition'] == 'excluded'
                                and row['locator'].startswith('Slide 1 speaker notes') for row in inventory))
            self.assertEqual(limitations, [])

    def test_hidden_shape_text_and_render_package_exclude_private_content(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('chart-notes.pptx', base / 'hidden.pptx', self.hidden_shape)
            observed = []
            def inspect_render(command, **options):
                self.assertEqual(options['timeout'], 120)
                self.assertTrue(options['capture_output'])
                self.assertTrue(options['text'])
                with zipfile.ZipFile(command[-1]) as archive:
                    observed.append(archive.read('ppt/slides/slide1.xml').decode('utf-8'))
                return type('Completed', (), {'returncode': 0})()
            with patch.object(convert.subprocess, 'run', side_effect=inspect_render):
                result, text, inventory = self.extract(source, base / 'stage')
            self.assertNotIn('EXCLUDED_HIDDEN_SENTINEL', text)
            self.assertTrue(observed)
            self.assertNotIn('EXCLUDED_HIDDEN_SENTINEL', observed[0])
            exclusions = [row for row in inventory if row['disposition'] == 'excluded']
            self.assertTrue(any('hidden' in row['kind'] and 'Slide 1' in row['locator'] for row in exclusions))
            self.assertIn('speaker notes', text)
            self.assertFalse(result['complete'], 'A zero-exit renderer without a PDF cannot establish complete visuals')

    def test_word_footnote_and_comment_images_remain_retrievable(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('instructions.docx', base / 'notes.docx', self.note_images)
            result, text, inventory = self.extract(source, base / 'stage')
            self.assertTrue(result['complete'], result)
            self.assertEqual(result['limitations'], [])
            self.assertIn('FOOTNOTES_TEXT', text)
            self.assertIn('COMMENTS_TEXT', text)
            for locator in ('Footnotes 1', 'Comments appendix 1'):
                self.assertTrue(any(row['locator'] == locator and row['kind'] == 'image' for row in inventory))
            self.assertEqual(text.count('../assets/asset-'), 2)
            images = list((base / 'stage/assets').iterdir())
            self.assertEqual(len(images), 1, 'Repeated source asset can be shared without losing note links')
            with zipfile.ZipFile(ROOT / 'tests/fixtures/visual.docx') as archive:
                self.assertEqual(images[0].read_bytes(), archive.read('word/media/image1.png'))

    def test_empty_data_table_is_located_nonready_and_exact_formulas_survive(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            source = self.package('formulas.xlsx', base / 'data-table.xlsx', self.empty_data_table)
            result, text, inventory = self.extract(source, base / 'adverse')
            self.assertFalse(result['complete'])
            self.assertTrue(any(row['locator'] == 'Calculations!A2' and row['disposition'] == 'unsupported' for row in inventory))
            cells = [json.loads(line) for line in (base / 'adverse/cells.jsonl').read_text().splitlines()]
            cell = next(row for row in cells if row.get('address') == 'A2')
            self.assertEqual(cell['formula_metadata']['t'], 'dataTable')
            self.assertEqual(cell['recorded_value'], '4')
            self.assertEqual(cell['result_status'], 'cached/unverified')
            good, content, _ = self.extract(ROOT / 'tests/fixtures/formulas.xlsx', base / 'ordinary')
            self.assertTrue(good['complete'], good)
            self.assertIn('=B2+$C$1', content)
            self.assertIn('=B3*2', text)

    def numbering_conversion(self, directory, start, kind):
        base = Path(directory)
        base.mkdir(parents=True, exist_ok=True)
        w = convert.NS['w']
        numbering = (f'<w:numbering xmlns:w="{w}"><w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0">'
                     f'<w:start w:val="{start}"/><w:numFmt w:val="{kind}"/><w:lvlText w:val="%1."/>'
                     '</w:lvl></w:abstractNum><w:num w:numId="7"><w:abstractNumId w:val="1"/></w:num></w:numbering>')
        document = (f'<w:document xmlns:w="{w}"><w:body><w:p><w:pPr><w:numPr><w:ilvl w:val="0"/>'
                    '<w:numId w:val="7"/></w:numPr></w:pPr><w:r><w:t>Located list item</w:t></w:r>'
                    '</w:p><w:sectPr/></w:body></w:document>')
        source = self.package('instructions.docx', base / 'numbering.docx', lambda members: members.update({
            'word/numbering.xml': numbering.encode(), 'word/document.xml': document.encode()}))
        before = hashlib.sha256(source.read_bytes()).hexdigest()
        stage = base / 'stage'
        stage.mkdir()
        request = stage / 'request.json'
        request.write_text(json.dumps({
            'source': str(source), 'stage': str(stage), 'root': str(ROOT), 'source_name': source.name,
            'config': {'chunk_max_tokens': 200000, 'encoding': 'o200k_base'},
        }), encoding='utf-8')
        subprocess.run([sys.executable, '-B', '-X', 'utf8', str(ROOT / 'copies.py'), '_worker',
                        '--request', str(request)], cwd=stage, timeout=15, check=True, capture_output=True)
        result = json.loads((stage / 'result.json').read_text(encoding='utf-8'))
        blocks = [json.loads(line) for line in (stage / 'blocks.jsonl').read_text(encoding='utf-8').splitlines()]
        inventory = [json.loads(line) for line in (stage / 'feature-inventory.jsonl').read_text(encoding='utf-8').splitlines()]
        self.assertEqual(before, hashlib.sha256(source.read_bytes()).hexdigest())
        return result, ''.join(block['text'] for block in blocks), inventory

    def test_negative_letter_numbering_reports_location_without_hanging(self):
        with tempfile.TemporaryDirectory() as directory:
            result, text, inventory = self.numbering_conversion(directory, -1, 'lowerLetter')
            self.assertFalse(result['complete'])
            self.assertIn('Located list item', text)
            self.assertTrue(any(item['kind'] == 'numbering' and item['disposition'] == 'unsupported'
                                and item['locator'] == 'Word block 1' and 'Nonpositive' in item['detail'] for item in inventory))

    def test_zero_roman_numbering_reports_location_without_hanging(self):
        with tempfile.TemporaryDirectory() as directory:
            result, text, inventory = self.numbering_conversion(directory, 0, 'upperRoman')
            self.assertFalse(result['complete'])
            self.assertIn('Located list item', text)
            self.assertTrue(any(item['kind'] == 'numbering' and item['disposition'] == 'unsupported'
                                and item['locator'] == 'Word block 1' and 'Nonpositive' in item['detail'] for item in inventory))

    def test_negative_and_zero_decimal_numbering_remain_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            for start in (-1, 0):
                result, text, inventory = self.numbering_conversion(Path(directory) / str(start), start, 'decimal')
                self.assertTrue(result['complete'], result)
                self.assertIn(str(start) + '. Located list item', text)
                self.assertFalse(any(item['kind'] == 'numbering' and item['disposition'] == 'unsupported' for item in inventory))


if __name__ == '__main__':
    unittest.main()
