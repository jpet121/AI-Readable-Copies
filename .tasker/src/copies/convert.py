"""Local, source-located extraction in page/slide/paragraph/cell units."""
from pathlib import Path
from contextlib import closing
from functools import partial
from urllib.parse import urlsplit, unquote, quote
from urllib.request import url2pathname
import hashlib
import json
import os
import posixpath
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import zipfile
from lxml import etree as ET
from .store import atomic, read, NonReady, safe, validated_runtime_settings
from .chunks import make_chunks, write_master

NS = {
    'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships',
    'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
    'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
    's': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
    'c': 'http://schemas.openxmlformats.org/drawingml/2006/chart',
}

def tag(prefix, name):
    return '{' + NS[prefix] + '}' + name

def xml(z, name, *, optional=False):
    try:
        with z.open(name) as f:
            return ET.parse(f, ET.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)).getroot()
    except KeyError:
        if optional:
            return ET.Element('absent')
        raise

def rels(z, part):
    name = posixpath.join(posixpath.dirname(part), '_rels', posixpath.basename(part) + '.rels')
    out = {}
    try:
        z.getinfo(name)
    except KeyError:
        return out
    for e in xml(z, name):
        target = e.get('Target', '')
        external = e.get('TargetMode') == 'External'
        path = target if external else posixpath.normpath(posixpath.join(posixpath.dirname(part), target)).lstrip('/')
        if not external:
            if '..' in Path(path).parts:
                continue
            try:
                z.getinfo(path)
            except KeyError:
                continue
        out[e.get('Id')] = {'path': path, 'external': external, 'type': e.get('Type', '')}
    return out

def internal_relationships(relationships):
    return {key: value for key, value in relationships.items() if not value['external']}

def visible(e):
    if e.get('TargetMode') == 'External':
        return e.get('Type', '').endswith('/hyperlink')
    for p in [e, *e.iterancestors()]:
        if p.tag == tag('w', 'del'):
            return False
        for hidden in p.findall('./' + tag('w', 'rPr') + '/' + tag('w', 'vanish')):
            if hidden.get(tag('w', 'val'), '1') not in ('0', 'false', 'off'):
                return False
        for properties in p.findall('./*/' + tag('p', 'cNvPr')):
            if properties.get('hidden', '0') in ('1', 'true', 'on'):
                return False
    return True

def text(e, word=False):
    bits = []
    for n in e.iter():
        if word and (not visible(n)):
            continue
        value = n.text or ''
        tokens = {tag('w', 't'): value, tag('a', 't'): value,
                  tag('w', 'tab'): '\t', tag('w', 'br'): '\n', tag('a', 'br'): '\n',
                  tag('w', 'footnoteReference'): '[footnote ' + n.get(tag('w', 'id'), '?') + ']'}
        bits.append(tokens.get(n.tag, ''))
    return ''.join(bits)

def release(e):
    """Free processed siblings too; clear alone retains a book-sized XML skeleton."""
    e.clear()
    parent = e.getparent()
    if parent is not None:
        while e.getprevious() is not None:
            del parent[0]

def word_value(e, name, default=None):
    p = e.find('./' + tag('w', name)) if e is not None else None
    return p.get(tag('w', 'val'), default) if p is not None else default


def numbering_token(match, counters, levels):
    at = int(match.group(1)) - 1
    definition = levels.get(at)
    n = counters.get(at, int(word_value(definition, 'start', '1')))
    kind = word_value(definition, 'numFmt', 'decimal')
    decimal = {'decimal': str(n), 'decimalZero': str(n).zfill(2)}
    if kind in decimal:
        return decimal[kind]
    if n <= 0:
        raise ValueError('Nonpositive letter/Roman list counter; inspect the original numbering definition')
    if kind in ('lowerLetter', 'upperLetter'):
        value = ''
        while n:
            n, r = divmod(n - 1, 26)
            value = chr(65 + r) + value
        return {'lowerLetter': value.lower(), 'upperLetter': value}[kind]
    if kind in ('lowerRoman', 'upperRoman'):
        result = ''
        for v, s in [(1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'), (100, 'C'),
                     (90, 'XC'), (50, 'L'), (40, 'XL'), (10, 'X'), (9, 'IX'),
                     (5, 'V'), (4, 'IV'), (1, 'I')]:
            while n >= v:
                result += s
                n -= v
        return {'lowerRoman': result.lower(), 'upperRoman': result}[kind]
    raise ValueError('Unsupported numbering format ' + str(kind))


def numbering_properties(numbering, paragraph):
    if numbering['styles'] is None:
        styles = xml(numbering['archive'], 'word/styles.xml', optional=True)
        numbering['styles'] = {
            style.get(tag('w', 'styleId')): style
            for style in styles.findall('./' + tag('w', 'style'))
        }
        root = xml(numbering['archive'], 'word/numbering.xml', optional=True)
        numbering['numbering'] = root
        numbering['nums'] = {item.get(tag('w', 'numId')): item for item in root.findall('./' + tag('w', 'num'))}
    properties = {}
    sid = word_value(paragraph.find('./' + tag('w', 'pPr')), 'pStyle')
    chain = []
    seen = {None, ''}
    while sid not in seen:
        seen.add(sid)
        style = numbering['styles'].get(sid)
        if style is None:
            break
        chain.append(style)
        sid = word_value(style, 'basedOn')
    for element in [*reversed(chain), paragraph]:
        for item in element.xpath('./w:pPr/w:numPr/*[@w:val][self::w:numId or self::w:ilvl]', namespaces=NS):
            properties[ET.QName(item).localname] = item.get(tag('w', 'val'))
    return properties


def numbering_definition(numbering, numid, level, locator):
    num = numbering['nums'].get(numid)
    if num is None:
        numbering['sink'].event(locator, 'numbering', 'unsupported', 'List definition unavailable')
        return None
    identifier = word_value(num, 'abstractNumId')
    abstract = numbering['abstract'].get(identifier)
    if abstract is None:
        levels = numbering['numbering'].xpath(
            './w:abstractNum[@w:abstractNumId=$identifier][last()]/w:lvl', namespaces=NS, identifier=identifier)
        abstract = {
            int(item.get(tag('w', 'ilvl'), '0')): item
            for item in levels
        }
        numbering['abstract'][identifier] = abstract
    definition = abstract.get(level)
    overrides = {}
    for item in num.findall('./' + tag('w', 'lvlOverride')):
        overrides.setdefault(int(item.get(tag('w', 'ilvl'), '0')), item)
    override = overrides.get(level)
    if override is not None and override.find('./' + tag('w', 'lvl')) is not None:
        definition = override.find('./' + tag('w', 'lvl'))
    if definition is None:
        numbering['sink'].event(locator, 'numbering', 'unsupported', 'List level definition unavailable')
        return None
    return abstract, definition, override


def numbering_prefix(numbering, paragraph, locator):
    props = numbering_properties(numbering, paragraph)
    numid = props.get('numId')
    if numid in (None, '', '0'):
        return ''
    level = int(props.get('ilvl', '0'))
    resolved = numbering_definition(numbering, numid, level, locator)
    if resolved is None:
        return ''
    abstract, definition, override = resolved
    start = int(word_value(override, 'startOverride', word_value(definition, 'start', '1')))
    counters = numbering['counters'].setdefault(numid, {})
    counters[level] = counters.get(level, start - 1) + 1
    for deeper in list(counters):
        if deeper <= level:
            continue
        if word_value(abstract.get(deeper), 'lvlRestart', '1') == '0':
            continue
        del counters[deeper]
    kind = word_value(definition, 'numFmt', 'decimal')
    pattern = word_value(definition, 'lvlText', '%' + str(level + 1) + '.')
    if kind == 'bullet':
        return '  ' * level + '- '
    try:
        levels = {**abstract, level: definition}
        replace = partial(numbering_token, counters=counters, levels=levels)
        return '  ' * level + re.sub('%([1-9])', replace, pattern) + ' '
    except ValueError as exc:
        numbering['sink'].event(locator, 'numbering', 'unsupported', str(exc))
        return ''

def word_paragraph(p, relationships, numbering, locator):
    value = numbering_prefix(numbering, p, locator) + text(p, True)
    for h in p.iter(tag('w', 'hyperlink')):
        r = relationships.get(h.get(tag('r', 'id')))
        if r:
            value += '\nLink ' + text(h, True) + ': ' + r['path']
    return value

class Sink:

    def __init__(self, stage, resume_pages=False):
        self.stage = Path(stage)
        self.progress = self.stage / 'extraction-progress.json'
        self.saved = read(self.progress) if self.progress.exists() else {'units': 0, 'offset': 0}
        self.units = 0
        for name in ('blocks.jsonl', 'feature-inventory.jsonl', 'assets', 'temp'):
            safe(self.stage, self.stage / name, False)
        p = self.stage / 'blocks.jsonl'
        p.touch(exist_ok=True)
        self.out = p.open('r+b')
        self.out.truncate(self.saved['offset'])
        self.out.seek(self.saved['offset'])
        self.assets = self.stage / 'assets'
        self.assets.mkdir(exist_ok=True)
        self.limitations = []
        self.needs_render = False
        self.rendered = False
        self.resume_pages = resume_pages
        inv = self.stage / 'feature-inventory.jsonl'
        inv.touch(exist_ok=True)
        with inv.open('r+b') as f:
            f.truncate(self.saved.get('inventory_offset', 0) if resume_pages else 0)
        with inv.open(encoding='utf-8') as f:
            for line in f:
                r = json.loads(line)
                if r['disposition'] in ('unsupported', 'review', 'uncertain') and len(self.limitations) < 100:
                    self.limitations.append(r['locator'] + ': ' + r['detail'])
        if resume_pages:
            self.units = self.saved['units']
        self.inventory = inv.open('a', encoding='utf-8')

    def event(self, locator, kind, disposition, detail):
        self.inventory.write(json.dumps({'locator': locator, 'kind': kind, 'disposition': disposition, 'detail': detail}, ensure_ascii=False) + '\n')
        if disposition in ('unsupported', 'review', 'uncertain') and len(self.limitations) < 100:
            self.limitations.append(locator + ': ' + detail)
        if disposition == 'needs-render':
            self.needs_render = True

    def emit(self, locator, value, kind='text'):
        self.units += 1
        if self.units <= self.saved['units']:
            return
        for offset in range(0, len(value), 65536):
            piece = value[offset:offset + 65536]
            continuation = ''
            if offset or len(value) > 65536:
                continuation = f' (continued chars {offset}–{offset + len(piece)})'
            record = {'id': str(self.units) + ':' + str(offset), 'locator': locator + continuation,
                      'kind': kind, 'text': piece}
            self.out.write((json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8'))
        self.out.flush()
        os.fsync(self.out.fileno())
        self.inventory.flush()
        os.fsync(self.inventory.fileno())
        atomic(self.progress, {'units': self.units, 'offset': self.out.tell(), 'last_locator': locator, 'inventory_offset': self.inventory.tell()})

    def finish(self):
        self.out.close()
        self.inventory.close()

def image_assets(z, element, sink, locator, relationships, renderable):
    links = []
    for node in element.iter(tag('a', 'blip')):
        if not visible(node):
            continue
        relationship = relationships.get(node.get(tag('r', 'embed')))
        if not relationship or relationship['external']:
            sink.event(locator, 'image', 'unsupported', 'Image relationship unavailable/external')
            continue
        target = relationship['path']
        extension = Path(target).suffix.lower()
        name = 'asset-' + hashlib.sha256(target.encode()).hexdigest()[:16] + extension
        destination = sink.assets / name
        if not destination.exists():
            with z.open(target) as source, destination.open('wb') as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
        if extension not in ('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg'):
            disposition = 'needs-render' if renderable else 'unsupported'
            sink.event(locator, 'image', disposition, 'Image encoding needs rendered fallback: ' + extension)
        sink.event(
            locator, 'image', 'included',
            'Extracted local image; description is factual locator, not image interpretation',
        )
        links.append(f'![Visual at {locator}](../assets/{name})\n')
    return ''.join(links)


def extract_images(z, e, sink, locator, relationships, renderable=True):
    disposition = 'needs-render' if renderable else 'unsupported'
    detail = 'Chart/diagram requires local rendered fallback'
    if not renderable:
        detail += '; note/comment visual correspondence is unavailable'
    selectors = (
        'self::c:chart',
        'self::w:pict',
        'self::w:drawing[not(.//a:blip)]',
        'contains(namespace-uri(), "diagram")',
        'contains(namespace-uri(), "wordprocessingShape")',
        'contains(namespace-uri(), "wordprocessingGroup")',
    )
    candidates = e.xpath(
        'descendant-or-self::*[' + ' or '.join(selectors) + ']',
        namespaces=NS,
    )
    for node in candidates:
        if not visible(node):
            continue
        sink.event(
            locator, 'visual-render', disposition,
            detail,
        )
    return image_assets(z, e, sink, locator, relationships, renderable)

def word_row(z, row, sink, number, relationships, numbering):
    locator = f'Word table row {number}'
    values = []
    before = row.find('./' + tag('w', 'trPr') + '/' + tag('w', 'gridBefore'))
    column = 1 + (int(before.get(tag('w', 'val'), '0')) if before is not None else 0)
    for cell in row.findall('./' + tag('w', 'tc')):
        span = cell.find('./' + tag('w', 'tcPr') + '/' + tag('w', 'gridSpan'))
        width = int(span.get(tag('w', 'val'), '1')) if span is not None else 1
        merge = cell.find('./' + tag('w', 'tcPr') + '/' + tag('w', 'vMerge'))
        label = str(column) if width == 1 else f'{column}–{column + width - 1}'
        cell_locator = locator + ' column ' + label
        paragraphs = cell.findall('.//' + tag('w', 'p'))
        value = '\n'.join(
            word_paragraph(paragraph, relationships, numbering, cell_locator)
            for paragraph in paragraphs
        )
        merge_label = '' if merge is None else ' (vertical merge ' + merge.get(tag('w', 'val'), 'continue') + ')'
        values.append('Column ' + label + merge_label + ': ' + value)
        column += width
    content = '\n' + locator + '\n' + '\n'.join(values) + '\n'
    images = extract_images(z, row, sink, locator, relationships)
    sink.emit(locator, content + images, 'table_row')
    sink.event(locator, 'table-row', 'included',
               'Addressed columns preserve associations; column numbers are generated locators')
    release(row)


def _finish_word_table(element, sink):
    if any(parent.tag == tag('w', 'tbl') for parent in element.iterancestors()):
        sink.event(
            'Nested Word table', 'table-order', 'uncertain',
            'Nested table is separately located; verify parent/child reading order against original',
        )
        element.clear()
    else:
        release(element)


def word_records(z, sink):
    with z.open('word/document.xml') as stream:
        records = ET.iterparse(
            stream, events=('end',),
            resolve_entities=False, no_network=True,
        )
        for _, element in records:
            if element.tag in (tag('w', 'ins'), tag('w', 'del')):
                sink.event(
                    'Word tracked-change element', 'revision', 'review',
                    'Unresolved tracked changes require review; no silent accept/reject',
                )
            if element.tag == tag('w', 'vanish'):
                sink.event('Word hidden-run declaration', 'hidden', 'excluded',
                           'Hidden text excluded by approved policy')
            if element.tag != tag('w', 'tbl'):
                yield element
                continue
            _finish_word_table(element, sink)
            yield element


def word_notes(z, sink, numbering, filename, label, element):
    if filename not in z.namelist():
        return
    relationships = rels(z, filename)
    with z.open(filename) as stream:
        notes = ET.iterparse(stream, events=('end',), tag=tag('w', element),
                             resolve_entities=False, no_network=True)
        for _, note in notes:
            if note.get(tag('w', 'type')) in ('separator', 'continuationSeparator'):
                note.clear()
                continue
            locator = label + ' ' + note.get(tag('w', 'id'), '?')
            paragraphs = note.findall('.//' + tag('w', 'p'))
            value = '\n'.join(word_paragraph(p, relationships, numbering, locator) for p in paragraphs)
            images = extract_images(z, note, sink, locator, relationships, renderable=False)
            sink.emit(locator, '\n## ' + locator + '\n' + value + '\n' + images)
            sink.event(locator, 'note/comment', 'included', 'Approved labeled appendix')
            release(note)


def word(z, sink):
    relationships = rels(z, 'word/document.xml')
    numbering = {
        'archive': z,
        'sink': sink,
        'styles': None,
        'nums': {},
        'abstract': {},
        'counters': {},
    }
    paragraph = row = 0
    for element in word_records(z, sink):
        if element.xpath('self::w:p[not(ancestor::w:tc)]', namespaces=NS):
            paragraph += 1
            locator = f'Word block {paragraph}'
            value = word_paragraph(element, relationships, numbering, locator)
            style_name = word_value(element.find('./' + tag('w', 'pPr')), 'pStyle', '')
            heading = re.search(r'heading\s*(\d+)', style_name, re.I)
            prefix = '#' * min(int(heading.group(1)) + 1, 6) + ' ' if heading else ''
            images = extract_images(z, element, sink, locator, relationships)
            sink.emit(locator, f'\n<!-- {locator} -->\n{prefix}{value}\n' + images)
            sink.event(locator, 'paragraph', 'included' if value else 'empty',
                       'Visible text only; hidden/deleted content excluded, revisions separately flagged')
            release(element)
        elif element.tag == tag('w', 'tr'):
            row += 1
            word_row(z, element, sink, row, relationships, numbering)
    word_notes(z, sink, numbering, 'word/footnotes.xml', 'Footnotes', 'footnote')
    word_notes(z, sink, numbering, 'word/endnotes.xml', 'Endnotes', 'endnote')
    word_notes(z, sink, numbering, 'word/comments.xml', 'Comments appendix', 'comment')
    for name in z.namelist():
        if name.startswith('word/embeddings/'):
            sink.event(name, 'embedded-object', 'unsupported', 'Embedded object needs explicit original/adapter review')


def presentation_note(z, part, sink, locator):
    """Extract one speaker-note appendix with its included text and visuals."""
    notes = xml(z, part)
    notes_locator = locator + ' speaker notes'
    shapes = notes.xpath('.//p:sp | .//p:pic | .//p:graphicFrame | .//p:cxnSp | .//p:grpSp', namespaces=NS)
    for index, shape in enumerate(shapes, 1):
        placeholder = shape.find('./*/' + tag('p', 'nvPr') + '/' + tag('p', 'ph'))
        if not visible(shape):
            kind = 'hidden-object'
            detail = 'Hidden speaker-note object content excluded by approved policy'
        elif placeholder is not None and placeholder.get('type') in ('sldImg', 'sldNum', 'hdr', 'ftr', 'dt'):
            kind = 'notes-placeholder'
            detail = 'Slide preview or decorative notes placeholder excluded by approved policy'
        else:
            continue
        sink.event(notes_locator + f' object {index}', kind, 'excluded', detail)
        shape.getparent().remove(shape)
    values = []
    for shape in notes.findall('.//' + tag('p', 'sp')):
        for paragraph in shape.findall('.//' + tag('a', 'p')):
            values.append(text(paragraph))
    relationships = rels(z, part)
    images = extract_images(z, notes, sink, notes_locator, relationships, renderable=False)
    sink.emit(notes_locator, '\n## ' + locator + ' — speaker notes\n' + '\n'.join(values) + '\n')
    sink.emit(notes_locator + ' images', images, 'visual')


def presentation_slides(z, sink):
    """Yield visible slides with their original numbers and native render positions."""
    root = xml(z, 'ppt/presentation.xml')
    relationships = rels(z, 'ppt/presentation.xml')
    visible_index = 0
    for number, item in enumerate(root.findall('.//' + tag('p', 'sldId')), 1):
        part = relationships[item.get(tag('r', 'id'))]['path']
        slide = xml(z, part)
        locator = f'Slide {number}'
        if slide.get('show', '1') in ('0', 'false'):
            sink.event(locator, 'hidden-slide', 'excluded', 'Hidden slide and its notes excluded by approved policy')
            continue
        visible_index += 1
        slide_relationships = rels(z, part)
        sink.emit(locator, '\n# ' + locator + '\n')
        shape_indexes = {shape: index for index, shape in enumerate(slide.findall('.//' + tag('p', 'sp')), 1)}
        tables = prune_excluded(slide.findall('.//' + tag('a', 'tbl')))
        properties = slide.findall('.//' + tag('p', 'cNvPr'))
        for prop in properties:
            shape = prop.getparent().getparent()
            if not visible(shape):
                sink.event(locator + ' object ' + prop.get('id', '?'), 'hidden-object', 'excluded',
                           'Hidden presentation object content excluded by approved policy')
        prune_excluded(slide.xpath('.//p:cNvPr/../..', namespaces=NS))
        for shape in slide.findall('.//' + tag('p', 'sp')):
            index = shape_indexes[shape]
            lines = [text(paragraph) for paragraph in shape.findall('.//' + tag('a', 'p'))]
            sink.emit(locator + f' shape {index}', '\n'.join(lines) + '\n')
        yield slide, tables, slide_relationships, visible_index, locator


def _emit_slide_tables(tables, sink, locator):
    for table_index, table in tables:
        for row_index, row in enumerate(table.findall('./' + tag('a', 'tr')), 1):
            values = [f'Column {index + 1}: {text(cell)}'
                      for index, cell in enumerate(row.findall('./' + tag('a', 'tc')))]
            sink.emit(
                f'{locator} table {table_index} row {row_index}',
                '\n'.join(values) + '\n', 'table_row')


def presentation(z, sink):
    render_needed = []
    for slide, tables, slide_relationships, visible_index, locator in presentation_slides(z, sink):
        _emit_slide_tables(tables, sink, locator)
        sink.emit(
            locator + ' images',
            extract_images(z, slide, sink, locator, slide_relationships), 'visual')
        # Native geometry can carry meaning even when its shapes also contain text.
        render_needed.append((visible_index, locator))
        for relationship in internal_relationships(slide_relationships).values():
            if relationship['type'].endswith('/notesSlide'):
                presentation_note(z, relationship['path'], sink, locator)
                continue
            if relationship['type'].endswith('/comments'):
                value = '\n'.join(xml(z, relationship['path']).itertext())
                sink.emit(
                    locator + ' comments appendix',
                    '\n## ' + locator + ' — comments appendix\n' + value + '\n')
        sink.event(
            locator, 'slide', 'included',
            'Visible source slide, speaker notes and located visuals/tables')
    return render_needed


def workbook_context(z, database):
    import openpyxl.styles.numbers as numbers
    styles = xml(z, 'xl/styles.xml', optional=True)
    custom = {int(item.get('numFmtId')): item.get('formatCode')
              for item in styles.findall('.//' + tag('s', 'numFmt'))}
    formats = {}
    for index, item in enumerate(styles.findall('./' + tag('s', 'cellXfs') + '/' + tag('s', 'xf'))):
        identifier = int(item.get('numFmtId', '0'))
        formats[index] = custom.get(identifier, numbers.BUILTIN_FORMATS.get(identifier, 'General'))
    database.execute('CREATE TABLE IF NOT EXISTS strings (id INTEGER PRIMARY KEY, value TEXT)')
    database.execute('DELETE FROM strings')
    if 'xl/sharedStrings.xml' not in z.namelist():
        database.commit()
        return formats
    with z.open('xl/sharedStrings.xml') as stream:
        records = ET.iterparse(stream, events=('end',), tag=tag('s', 'si'),
                               resolve_entities=False, no_network=True)
        for index, (_, element) in enumerate(records):
            values = element.xpath('.//s:t[not(ancestor::s:rPh)]', namespaces=NS)
            value = ''.join(item.text or '' for item in values)
            database.execute('INSERT INTO strings VALUES (?,?)', (index, value))
            release(element)
            if index % 1000 == 0:
                database.commit()
    database.commit()
    return formats


def cell_formula(element, masters, locator, value, sink):
    from openpyxl.formula.translate import Translator
    formula = element.find('./' + tag('s', 'f'))
    if formula is None:
        return {
            'formula': None,
            'formula_metadata': None,
            'result_status': 'recorded literal',
            'blank': value is None,
        }
    content = formula.text
    metadata = dict(formula.attrib)
    if formula.get('t') == 'shared':
        key = formula.get('si')
        address = element.get('r')
        if content:
            masters[key] = (address, '=' + content)
        elif key in masters:
            origin, master = masters[key]
            content = Translator(master, origin=origin).translate_formula(address).lstrip('=')
    if not content:
        kind = formula.get('t', 'normal')
        sink.event(locator, 'formula', 'unsupported',
                   'Formula text unavailable for ' + kind + ' formula; inspect original dependencies')
    result = 'cached/unverified' if value is not None else 'unavailable'
    return {
        'formula': '=' + content if content else None,
        'formula_metadata': metadata,
        'result_status': result,
        'blank': False,
    }


def _hidden_cell(element, hidden_columns):
    from openpyxl.utils.cell import column_index_from_string
    column = column_index_from_string(re.match(r'[A-Za-z]+', element.get('r')).group())
    return element.getparent().get('hidden') in ('1', 'true') or any(lo <= column <= hi for lo, hi in hidden_columns)


def worksheet_cells(stream, name, sink):
    hidden_columns = []
    labels = {
        tag('s', 'col'): ('columns', 'hidden-columns', 'Hidden column contents excluded by approved policy'),
        tag('s', 'row'): ('row', 'hidden-row', 'Hidden row contents excluded by approved policy'),
    }
    records = ET.iterparse(stream, events=('end',), tag=(tag('s', 'c'), tag('s', 'row'), tag('s', 'col')),
                           resolve_entities=False, no_network=True)
    for _, element in records:
        if element.tag == tag('s', 'c'):
            if _hidden_cell(element, hidden_columns):
                release(element)
                continue
            yield element
            release(element)
            continue
        if element.get('hidden') not in ('1', 'true'):
            release(element)
            continue
        noun, kind, detail = labels[element.tag]
        address = element.get('r', '?')
        if element.tag == tag('s', 'col'):
            hidden_columns.append((int(element.get('min')), int(element.get('max'))))
            address = element.get('min') + ':' + element.get('max')
        sink.event('Sheet ' + name + ' ' + noun + ' ' + address, kind, 'excluded', detail)
        release(element)


def _recorded_value(element, database):
    kind = element.get('t', 'n')
    stored = element.find('./' + tag('s', 'v'))
    value = stored.text if stored is not None else None
    if kind == 's' and value is not None:
        found = database.execute('SELECT value FROM strings WHERE id=?', (int(value),)).fetchone()
        value = found[0] if found else None
    elif kind == 'inlineStr':
        value = ''.join(element.find('./' + tag('s', 'is')).itertext())
    return kind, value


def worksheet(z, part, name, sink, cells, formats, database, date_system):
    masters = {}
    sink.emit('Sheet ' + name, '\n# Sheet ' + name + '\n')
    with z.open(part) as stream:
        for element in worksheet_cells(stream, name, sink):
            kind, value = _recorded_value(element, database)
            style_index = int(element.get('s', '0'))
            address = element.get('r')
            record = {
                'record': 'cell',
                'sheet': name,
                'address': address,
                'type': kind,
                'recorded_value': value,
                'number_format': formats.get(style_index, 'General'),
                'date_system': date_system,
            }
            record.update(cell_formula(element, masters, f'{name}!{address}', value, sink))
            serialized = json.dumps(record, ensure_ascii=False) + '\n'
            cells.write(serialized)
            sink.emit(f'{name}!{address}', serialized, 'cell')


def workbook_sheets(z, book, sink, cells, formats, database, date_system):
    relationships = internal_relationships(rels(z, 'xl/workbook.xml'))
    render_needed = False
    for sheet in book.findall('.//' + tag('s', 'sheet')):
        name = sheet.get('name')
        if sheet.get('state', 'visible') != 'visible':
            sink.event('Sheet ' + name, 'hidden-sheet', 'excluded', sheet.get('state') + ' sheet content excluded by approved policy')
            continue
        part = relationships[sheet.get(tag('r', 'id'))]['path']
        worksheet(z, part, name, sink, cells, formats, database, date_system)
        for relationship in internal_relationships(rels(z, part)).values():
            if relationship['type'].endswith('/comments'):
                value = '\n'.join(xml(z, relationship['path']).itertext())
                sink.emit(
                    'Sheet ' + name + ' comments appendix',
                    '\n## Comments appendix — ' + name + '\n' + value + '\n')
            if relationship['type'].endswith('/drawing'):
                drawing = xml(z, relationship['path'])
                drawing_relationships = rels(z, relationship['path'])
                images = extract_images(z, drawing, sink, 'Sheet ' + name + ' drawing', drawing_relationships)
                sink.emit('Sheet ' + name + ' drawings', images, 'visual')
                render_needed = render_needed or bool(drawing.findall('.//' + tag('c', 'chart')))
        sink.event(
            'Sheet ' + name, 'worksheet', 'included',
            'Addressed exact literals/formulas/results and number formats; '
            'omitted empty cells distinct from numeric zero')
    return render_needed


def workbook(z, sink):
    book = xml(z, 'xl/workbook.xml')
    date1904 = book.xpath('boolean(./s:workbookPr[@date1904="1" or @date1904="true"])', namespaces=NS)
    definitions = [{
        'name': item.get('name'),
        'localSheetId': item.get('localSheetId'),
        'hidden': item.get('hidden'),
        'definition': item.text,
    } for item in book.findall('.//' + tag('s', 'definedName'))]
    metadata = {
        'record': 'workbook',
        'names': definitions,
        'date_system': '1904' if date1904 else '1900',
        'external_links': 'unavailable/unverified; not refreshed',
    }
    path = sink.stage / 'temp/shared-strings.sqlite'
    path.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(path)) as database, (sink.stage / 'cells.jsonl').open(
        'w', encoding='utf-8'
    ) as cells:
        formats = workbook_context(z, database)
        cells.write(json.dumps(metadata) + '\n')
        sink.emit('Workbook definitions', json.dumps(metadata, ensure_ascii=False) + '\n', 'workbook_metadata')
        render_needed = workbook_sheets(z, book, sink, cells, formats, database, metadata['date_system'])
    return render_needed


def prune_excluded(elements):
    retained = []
    for index, element in enumerate(list(elements), 1):
        parent = element.getparent()
        if parent is not None and not visible(element):
            parent.remove(element)
        else:
            retained.append((index, element))
    return retained


def _copy_render_member(original, cleaned, info):
    tree = None
    if info.filename.endswith('.rels'):
        tree = xml(original, info.filename)
        prune_excluded(tree)
    elif info.filename.startswith('ppt/') and info.filename.endswith('.xml'):
        tree = xml(original, info.filename)
        prune_excluded(tree.xpath('.//p:cNvPr/../..', namespaces=NS))
    elif info.filename.startswith('word/') and info.filename.endswith('.xml'):
        tree = xml(original, info.filename)
        prune_excluded(tree.iter(tag('w', 'r')))
    if tree is not None:
        cleaned.writestr(info.filename, ET.tostring(tree, xml_declaration=True, encoding='utf-8'))
        return
    with original.open(info) as content, cleaned.open(info.filename, 'w', force_zip64=True) as destination_member:
        shutil.copyfileobj(content, destination_member, 1024 * 1024)


def render_package(source, output):
    """Return the filtered Office copy and its native PDF export setting."""
    destination = output / Path(source).name
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED) as cleaned:
        for info in original.infolist():
            _copy_render_member(original, cleaned, info)
    filters = {'.pptx': (
        'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"false"},'
        '"ExportNotesPages":{"type":"boolean","value":"false"}}')}
    export = filters.get(destination.suffix.lower(), 'pdf')
    return destination, export


def office_pages(pdf_path, sink, slides, returncode):
    if returncode or not pdf_path.exists():
        sink.event('Office visuals', 'render', 'unsupported', 'Local Office rendering failed; inspect original')
        return
    import pypdfium2 as pdfium
    document = pdfium.PdfDocument(pdf_path)
    selected = slides or [(index + 1, 'Rendered source page ' + str(index + 1)) for index in range(len(document))]
    try:
        complete = bool(selected)
        for index, locator in selected:
            if index > len(document):
                complete = False
                sink.event(locator, 'render', 'unsupported', 'Rendered slide/page correspondence unavailable')
                continue
            page = document[index - 1]
            asset = sink.assets / f'office-render-{index:05}.png'
            try:
                page.render(scale=2).to_pil().save(asset)
            finally:
                page.close()
            sink.emit(locator + ' rendered fallback',
                      f'\n![Labeled whole-page/slide fallback: {locator}](../assets/{asset.name})\n', 'visual')
            sink.event(locator, 'render', 'included',
                       'Actual local whole-page/slide fallback; native source locators remain authoritative; '
                       'derived render is not source formula-cache evidence')
            sink.rendered = True
        return complete
    finally:
        document.close()


def _renderer_profile(stage):
    stage = Path(stage)
    private = stage.parts[-3:-1] == ('.runtime', 'staging')
    if private:
        activity = stage.parents[2]
        base = safe(activity, activity / '.runtime/lo', False)
        base.mkdir(parents=True, exist_ok=True)
        profile = Path(tempfile.mkdtemp(prefix='', dir=base))
    else:
        profile = stage / 'temp/libreoffice-profile'
    (profile / 'user').mkdir(parents=True, exist_ok=True)
    settings = (
        '<?xml version="1.0"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
        '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
        '<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>'
    )
    (profile / 'user/registrymodifications.xcu').write_text(settings, encoding='utf-8')
    return profile, private


def _profile_uri(profile):
    profile_uri = profile.resolve().as_uri()
    if os.name == 'nt':
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(profile.resolve()), buffer, len(buffer))
        if 0 < length < len(buffer):
            profile_uri = Path(buffer.value).as_uri()
    return profile_uri


def render_office(source, sink, root, slides=None):
    executable = Path(root) / 'tools/LibreOffice/program/soffice.com' if os.name == 'nt' else Path(shutil.which('soffice') or '/missing/soffice')
    if (Path(__file__).resolve().parents[2] / 'runtime.json').exists():
        executable = validated_runtime_settings()['renderer']
    if not executable.exists():
        sink.event('Office visuals', 'render', 'unsupported', 'Local LibreOffice renderer unavailable')
        return
    profile, private = _renderer_profile(sink.stage)
    output = sink.stage / 'temp/render'
    output.mkdir(parents=True, exist_ok=True)
    render_source, export = render_package(source, output)
    profile_uri = _profile_uri(profile)
    command = [str(executable), '-env:UserInstallation=' + profile_uri,
               '-env:CrashDumpEnable=false', '--headless', '--norestore', '--nodefault', '--convert-to', export,
               '--outdir', str(output), str(render_source)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    pdf_path = output / (render_source.stem + '.pdf')
    if office_pages(pdf_path, sink, slides, result.returncode) and private:
        # LibreOffice extension caches can exceed MAX_PATH on Windows.
        if os.name == 'nt' and profile.resolve().drive.endswith(':'):
            profile = '\\\\?\\' + str(profile.resolve())
        shutil.rmtree(profile, ignore_errors=True)


def relocate_pdf_images(value, markdown_path, stage):
    """Published chunks refer to immutable bundle assets, never staging URIs."""
    stage = Path(stage).resolve()
    renamed = {}
    pieces = []
    offset = 0
    for match in re.finditer(r'(!\[[^\]]*\]\()([^\n]+?)(\))', value):
        pieces.append(value[offset:match.start()])
        uri = urlsplit(match.group(2))
        if uri.scheme not in ('', 'file'):
            raise NonReady('Unexpected remote PDF image reference; inspect original')
        if uri.scheme == 'file':
            if uri.netloc and uri.netloc.lower() != 'localhost':
                raise NonReady('Nonlocal PDF image reference')
            asset = Path(url2pathname(uri.path)).resolve()
        else:
            asset = (Path(markdown_path).parent / unquote(uri.path)).resolve()
        # The published bundle path is longer than the staging path on Windows.
        if asset in renamed:
            asset = renamed[asset]
        if not asset.is_relative_to(stage / 'assets') or not asset.is_file():
            raise NonReady('Missing or escaped PDF image asset')
        if os.name == 'nt' and re.fullmatch(r'image_[0-9]+_[a-f0-9]{64}\.png', asset.name):
            short = asset.with_name(f'img-{len(renamed)}.png')
            renamed[asset] = asset.rename(short)
            asset = short
        relative = os.path.relpath(asset, stage / 'chunks').replace('\\', '/')
        pieces.append(match.group(1) + quote(relative, safe='/.-_') + match.group(3))
        offset = match.end()
    pieces.append(value[offset:])
    return ''.join(pieces)


def pdf_unit(document, number, converter, sink):
    import pypdfium2 as pdfium
    from docling.datamodel.base_models import ConversionStatus
    # Docling hashes its input; isolate one page to avoid rehashing a whole book.
    unit_path = sink.stage / 'temp' / f'unit-{number}.pdf'
    unit_path.parent.mkdir(exist_ok=True)
    unit = pdfium.PdfDocument.new()
    try:
        unit.import_pages(document, [number - 1])
        unit.save(unit_path)
    finally:
        unit.close()
    result = converter.convert(unit_path, page_range=(1, 1), raises_on_error=True)
    if result.status != ConversionStatus.SUCCESS or result.errors:
        detail = 'Converter reported ' + str(result.status) + ' with ' + str(len(result.errors)) + ' processing errors; review the original'
        sink.event(f'Page {number}', 'converter-status', 'uncertain', detail)
    from docling_core.types.doc import ImageRefMode, ContentLayer
    path = sink.stage / 'temp' / f'page-{number}.md'
    result.document.save_as_markdown(
        path, artifacts_dir=sink.assets / f'page-{number:05}', image_mode=ImageRefMode.REFERENCED,
        included_content_layers={ContentLayer.BODY, ContentLayer.FURNITURE, ContentLayer.NOTES})
    value = relocate_pdf_images(path.read_text(encoding='utf-8'), path, sink.stage)
    page = document[number - 1]
    image = sink.assets / f'page-{number:05}.png'
    try:
        page.render(scale=1.5).to_pil().save(image)
        links = pdf_links(document, page, number, sink)
    finally:
        page.close()
    if not value.strip():
        sink.event(f'Page {number}', 'OCR/text', 'uncertain', 'No recovered readable text; inspect original/page image')
    sink.event(f'Page {number}', 'text-and-visual', 'included',
               'Local text/layout/OCR extraction; whole-page fallback retains vector/picture content, no inferred chart claims')
    sink.emit(f'Page {number}', f'\n# Page {number}\n' + value + links +
              f'\n![Whole-page visual fallback — page {number}](../assets/{image.name})\n', 'page')
    del result
    try:
        unit_path.unlink()
    except PermissionError:
        pass  # Retain content locally; worker reserve checks still apply.


def pdf(request):
    import pypdfium2 as pdfium
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    source = Path(request['source'])
    options = PdfPipelineOptions(
        artifacts_path=Path(request['root']) / 'models/docling', enable_remote_services=False,
        allow_external_plugins=False, generate_page_images=True, generate_picture_images=True,
        do_ocr=True, ocr_options=RapidOcrOptions(lang=['en'], backend='onnxruntime'))
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(
        pipeline_options=options, backend=PyPdfiumDocumentBackend)})
    with closing(pdfium.PdfDocument(source)) as document:
        sink = Sink(Path(request['stage']), resume_pages=True)
        try:
            if not len(document):
                raise NonReady('PDF contains no pages')
            checkpoint = re.fullmatch(r'Page (\d+)', sink.saved.get('last_locator', ''))
            resume = int(checkpoint.group(1)) if checkpoint else 0
            for number in range(resume + 1, len(document) + 1):
                pdf_unit(document, number, converter, sink)
        finally:
            sink.finish()
    return source, sink


def pdf_link_target(document, action, number, sink):
    """Return URI data or a located omission; execute no source action."""
    import ctypes
    from pypdfium2 import raw
    if not action:
        return ''
    locator = f'Page {number} link'
    if raw.FPDFAction_GetType(action) != 3:
        sink.event(locator, 'link-action', 'unsupported',
                   'Non-URI/non-internal action is not executed; inspect original')
        return ''
    length = raw.FPDFAction_GetURIPath(document.raw, action, None, 0)
    if length > 65536:
        sink.event(locator, 'link', 'unsupported', 'Oversized URI target needs original inspection')
        return ''
    buffer = ctypes.create_string_buffer(max(1, length))
    raw.FPDFAction_GetURIPath(document.raw, action, buffer, length)
    encoded = buffer.value
    try:
        uri = encoded.decode('utf-8')
    except UnicodeDecodeError:
        uri = 'undecodable raw bytes (hex): ' + encoded.hex()
        sink.event(locator, 'link', 'uncertain',
                   'URI bytes are not UTF-8; original bytes retained as hex for review')
    return 'URI source link (data, not fetched): ' + uri


def pdf_links(document, page, number, sink):
    """Read original URI/internal destinations; never execute a link/action."""
    import ctypes
    from pypdfium2 import raw
    position = ctypes.c_int(0)
    link = raw.FPDF_LINK()
    values = []
    while raw.FPDFLink_Enumerate(page.raw, ctypes.byref(position), ctypes.byref(link)):
        destination = raw.FPDFLink_GetDest(document.raw, link)
        action = raw.FPDFLink_GetAction(link)
        if not destination and action:
            destination = raw.FPDFAction_GetDest(document.raw, action)
        if destination:
            index = raw.FPDFDest_GetDestPageIndex(document.raw, destination)
            if index < 0:
                sink.event(f'Page {number} link', 'link', 'uncertain', 'Unresolved internal source destination')
                continue
            value = 'Internal source link target: page ' + str(index + 1)
        else:
            value = pdf_link_target(document, action, number, sink)
        if value:
            values.append(value)
    if not values:
        return ''
    body = '\n'.join(values)
    return '\n## Original page links\n' + body + '\n'


def _read_office(archive, suffix, sink):
    if any('vbaproject' in name.lower() for name in archive.namelist()):
        raise NonReady('Macro-enabled source is outside approved initial matrix')
    if suffix == '.docx':
        word(archive, sink)
        return sink.needs_render, None
    if suffix == '.pptx':
        slides = presentation(archive, sink)
        return bool(slides), slides
    return workbook(archive, sink), None


def office(request):
    source = Path(request['source'])
    sink = Sink(Path(request['stage']))
    suffix = source.suffix.lower()
    try:
        with zipfile.ZipFile(source) as archive:
            needed, slides = _read_office(archive, suffix, sink)
        if needed:
            render_office(source, sink, request['root'], slides)
        if sink.needs_render and not sink.rendered:
            sink.event('Office required visual', 'render', 'unsupported',
                       'Required chart/diagram/image has no verified readable rendered fallback')
    finally:
        sink.finish()
    return source, sink


def deny_network(*args, **kwargs):
    target = kwargs.get('address', kwargs.get('host', args[0] if args else None))
    operation = 'DNS lookup'
    if args and isinstance(args[0], socket.socket):
        operation = 'socket connection'
    elif isinstance(target, tuple):
        operation = 'connection creation'
    raise RuntimeError('Runtime network access denied: conversion is local-only; blocked ' + operation)


def run(request):
    request = read(request)

    socket.socket.connect = deny_network
    socket.create_connection = deny_network
    socket.getaddrinfo = deny_network
    suffix = Path(request['source']).suffix.lower()
    if suffix == '.pdf':
        source, sink = pdf(request)
    elif suffix in ('.docx', '.pptx', '.xlsx'):
        source, sink = office(request)
    else:
        raise NonReady('Unsupported initial format; use PDF/DOCX/XLSX/PPTX')
    stage = sink.stage
    config = request['config']
    chunks = make_chunks(stage / 'blocks.jsonl', stage / 'chunks', config['chunk_max_tokens'], config['encoding'])
    write_master(stage, request['source_name'], chunks, sink.limitations)
    if (stage / 'cells.jsonl').exists():
        with (stage / 'content.md').open('a', encoding='utf-8') as stream:
            stream.write('\n[Canonical addressed cells, formulas and workbook definitions](cells.jsonl) — '
                         'read bounded relevant ranges; the file is not a single LLM chunk.\n')
    description = source.suffix.upper().lstrip('.') + ' source: ' + request['source_name']
    with (stage / 'blocks.jsonl').open(encoding='utf-8') as stream:
        first = stream.readline(1048577)
        if first:
            description += ' — ' + re.sub(r'\s+', ' ', json.loads(first)['text'])[:160]
    result = {'schema': 1, 'complete': not sink.limitations and chunks['chunk_count'] > 0,
              'limitations': sink.limitations, 'description': description, 'chunks': chunks,
              'network_policy': 'Python socket/DNS denied plus offline model configuration; native OS-wide confinement not certified',
              'provenance': 'feature-inventory.jsonl; chunks.jsonl; exact workbook cells.jsonl when applicable',
              'claim': 'Extraction output, not universal semantic correctness or actual user validation'}
    atomic(stage / 'result.json', result)
    return result
