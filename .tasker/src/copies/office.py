"""Read Office Open XML packages without activating embedded content."""

import hashlib
import json
import os
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote

from lxml import etree as ET

NS = {
    k: "http://schemas.openxmlformats.org/" + group + "/2006/main"
    for k, group in dict(w="wordprocessingml", a="drawingml", s="spreadsheetml", p="presentationml").items()
}
NS.update(
    r="http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    c="http://schemas.openxmlformats.org/drawingml/2006/chart",
)


def tag(k, name):
    return "{" + NS[k] + "}" + name


def xml(z, member):
    return ET.fromstring(z.read(member), ET.XMLParser(resolve_entities=False, no_network=True))


def relationships(z, name):
    folder, leaf = posixpath.split(name)
    file = f"{folder}/_rels/{leaf}.rels"
    out = {}
    if file in z.namelist():
        for rel in xml(z, file):
            target = unquote(rel.get("Target", ""))
            if rel.get("TargetMode") != "External" and ":" not in target:
                out[rel.get("Id")] = posixpath.normpath(posixpath.join(folder, target)).lstrip("/")
    return out


def pictures(z, node, refs, sink, loc):
    result = []
    for pic in node.iter(tag("a", "blip")):
        name = refs.get(pic.get(tag("r", "embed")))
        if (
            not name
            or name not in z.namelist()
            or Path(name).suffix.lower()
            not in {".png", ".jpeg", ".jpg", ".gif", ".bmp", ".tiff", ".wmf", ".emf"}
        ):
            sink.event(loc, "image", "unsupported", "Missing, external or unsupported image")
            continue
        data = z.read(name)
        path = sink.assets / ("asset-" + hashlib.sha256(data).hexdigest()[:24] + Path(name).suffix.lower())
        path.write_bytes(data)
        sink.event(loc, "image", "included", name)
        result.append(f"![Picture at {loc}](../assets/{path.name})")
    return "\n".join(result)


def hidden(node):
    for prop in list(node.iter(tag("p", "cNvPr"))):
        if prop.get("hidden") in ("1", "true", "on"):
            yield prop.getparent().getparent()


def slide_text(paragraph):
    parts = []
    for item in paragraph.iter():
        if item.tag == tag("a", "t"):
            parts.append(item.text or "")
        elif item.tag == tag("a", "br"):
            parts.append("\n")
    return "".join(parts)


def table_text(value):
    return value.replace("|", r"\|").replace("\n", "<br>")


def slide_content(z, name, sink, loc, notes=False):
    node = xml(z, name)
    refs = relationships(z, name)
    for obj in hidden(node):
        sink.event(loc, "hidden-object", "excluded", "Hidden shape")
        obj.getparent().remove(obj)
    for element in list(node.iter(tag("p", "ph"))):
        if notes and element.get("type") in ("sldImg", "sldNum", "hdr", "ftr", "dt"):
            parent = element.getparent().getparent().getparent()
            parent.getparent().remove(parent)
            sink.event(loc, "notes-placeholder", "excluded", "Slide or footer placeholder")
    if notes and node.find(".//c:chart", NS) is not None:
        sink.event(loc, "visual-render", "unsupported", "See original note chart")
    kind = "notes" if notes else "slide"
    links = pictures(z, node, refs, sink, loc)
    if links or node.find(".//a:tbl", NS) is not None or node.find(".//a:t", NS) is not None:
        sink.emit(loc, f"\n## {loc}\n", kind)
        slide_blocks(node, sink, loc, kind)
        if links:
            sink.emit(loc, links + "\n", kind)


def slide_blocks(node, sink, loc, kind):
    walk = ET.iterwalk(node, events=("start",), tag=(tag("a", "p"), tag("a", "tbl")))
    for _, block in walk:
        walk.skip_subtree()
        if block.tag == tag("a", "p"):
            content = slide_text(block)
            if content:
                sink.emit(loc, content + "\n", kind)
            continue
        for number, row in enumerate(block.findall("a:tr", NS), 1):
            cells = [
                table_text("\n".join(slide_text(p) for p in cell.iter(tag("a", "p"))))
                for cell in row.findall("a:tc", NS)
            ]
            sink.emit(f"{loc} row {number}", " | ".join(cells) + "\n", "table_row")


def presentation(z, sink):
    refs = relationships(z, "ppt/presentation.xml")
    visible = []
    for n, s in enumerate(xml(z, "ppt/presentation.xml").findall("p:sldIdLst/p:sldId", NS), 1):
        name = refs[s.get(tag("r", "id"))]
        loc = f"Slide {n}"
        if xml(z, name).get("show") in ("0", "false", "off"):
            sink.event(loc, "hidden-slide", "excluded", "Hidden slide")
            continue
        visible.append((len(visible) + 1, loc))
        slide_content(z, name, sink, loc)
        for note in relationships(z, name).values():
            if note.startswith("ppt/notesSlides/"):
                slide_content(z, note, sink, loc + " speaker notes", True)
    return visible


def prop(node, path, default=""):
    value = node.find(path, NS)
    return value.get(tag("w", "val"), default) if value is not None else default


class Lists:
    def __init__(self, z):
        self.counters = {}
        self.styles = {}
        self.numbers = {}
        if "word/styles.xml" in z.namelist():
            self.styles = {
                s.get(tag("w", "styleId")): prop(s, "w:pPr/w:numPr/w:numId")
                for s in xml(z, "word/styles.xml").findall("w:style", NS)
            }
        if "word/numbering.xml" in z.namelist():
            tree = xml(z, "word/numbering.xml")
            levels = {a.get(tag("w", "abstractNumId")): a for a in tree.findall("w:abstractNum", NS)}
            self.numbers = {
                n.get(tag("w", "numId")): levels[prop(n, "w:abstractNumId")]
                for n in tree.findall("w:num", NS)
            }

    def prefix(self, p, sink, loc):
        style = prop(p, "w:pPr/w:pStyle")
        if re.fullmatch("Heading[1-9]", style):
            return "#" * int(style[-1]) + " "
        num = prop(p, "w:pPr/w:numPr/w:numId", self.styles.get(style))
        if not num or num == "0":
            return ""
        depth = prop(p, "w:pPr/w:numPr/w:ilvl", "0")
        if num in self.numbers:
            level = self.numbers[num].find(f'w:lvl[@w:ilvl="{depth}"]', NS)
            if level is not None:
                return self.marker(num, depth, level, sink, loc)
        sink.event(loc, "numbering", "unsupported", "Missing list definition")
        return ""

    def marker(self, num, depth, level, sink, loc):
        for key in list(self.counters):
            if key[0] == num and int(key[1]) > int(depth):
                self.counters.pop(key)
        key = num, depth
        value = self.counters.get(key, int(prop(level, "w:start", "1")) - 1) + 1
        self.counters[key] = value
        indent = "  " * min(8, int(depth))
        if prop(level, "w:numFmt") == "bullet":
            return indent + "- "

        def render(m):
            slot = str(int(m[1]) - 1)
            config = self.numbers[num].find(f'w:lvl[@w:ilvl="{slot}"]', NS)
            if config is None:
                raise ValueError("Missing list level")
            count = self.counters.get((num, slot), int(prop(config, "w:start", "1")))
            return numeral(count, prop(config, "w:numFmt", "decimal"))

        try:
            return indent + re.sub("%([1-9])", render, prop(level, "w:lvlText", "%1.")) + " "
        except ValueError as exc:
            sink.event(loc, "numbering", "unsupported", str(exc))
            return ""


def numeral(n, kind):
    if kind in ("decimal", "decimalZero"):
        return str(n).zfill(2 if kind == "decimalZero" else 1)
    if n <= 0:
        raise ValueError("Nonpositive list start")
    if kind in ("upperLetter", "lowerLetter"):
        text = ""
        while n:
            n, letter = divmod(n - 1, 26)
            text = chr(65 + letter) + text
    elif kind in ("upperRoman", "lowerRoman") and n <= 3999:
        text = ""
        for digits, symbols in zip(str(n).zfill(4), ("M__", "CDM", "XLC", "IVX")):
            a, b, c = symbols
            text += ("", a, a * 2, a * 3, a + b, b, b + a, b + a * 2, b + a * 3, a + c)[int(digits)]
    else:
        raise ValueError("Unsupported numbering format " + kind)
    return text.lower() if kind.startswith("lower") else text


def strip_private(root):
    for removed in list(root.iter(tag("w", "del"))):
        removed.getparent().remove(removed)
        yield "Deleted revision"
    for run in list(root.iter(tag("w", "r"))):
        if prop(run, "w:rPr/w:vanish", "0") not in ("0", "false", "off") or any(
            tag("w", "val") not in v.attrib for v in run.findall("w:rPr/w:vanish", NS)
        ):
            run.getparent().remove(run)
            yield "Hidden run"


def word_part(z, name, sink, lists):
    root = xml(z, name)
    refs = relationships(z, name)
    folder, leaf = posixpath.split(name)
    part = f"{folder}/_rels/{leaf}.rels"
    if part in z.namelist():
        targets = {
            rel.get("Id"): rel.get("Target")
            for rel in xml(z, part)
            if rel.get("Type", "").endswith("/hyperlink")
        }
        for link in root.iter(tag("w", "hyperlink")):
            destination = targets.get(link.get(tag("r", "id")))
            if destination:
                ET.SubElement(link, tag("w", "t")).text = " (" + destination + ")"
    if name == "word/document.xml":
        root = root.find("w:body", NS)
    label = {"document": "Word block", "comments": "Comments appendix"}.get(
        Path(name).stem, Path(name).stem.title()
    )
    if root.find(".//w:ins", NS) is not None or root.find(".//w:del", NS) is not None:
        sink.event(name, "revision", "unsupported", "Check tracked changes")
    for reason in strip_private(root):
        sink.event(name, "hidden", "excluded", reason)
    for i, block in enumerate(root, 1):
        if block.tag == tag("w", "sectPr"):
            continue
        loc = f"{label} {i}"
        contents = word_text(block, lists, sink, loc)
        assets = pictures(z, block, refs, sink, loc)
        if contents or assets:
            head = f"<!-- {loc} -->\n" if label == "Word block" else f"## {loc}\n"
            sink.emit(loc, head + contents + "\n" + assets + "\n", "paragraph")


def word_text(block, lists, sink, loc):
    def text(p):
        chars = []
        for child in p.iter():
            if child.tag in (tag("w", "t"), tag("a", "t")):
                chars.append(child.text or "")
            elif child.tag == tag("w", "tab"):
                chars.append("\t")
            elif child.tag == tag("w", "p") and chars:
                chars.append("\n")
            elif child.tag in (tag("w", "br"), tag("w", "cr")):
                chars.append("\n")
            elif child.tag in (tag("w", "footnoteReference"), tag("w", "endnoteReference")):
                chars.append(" [note " + child.get(tag("w", "id"), "?") + "]")
        return "".join(chars)

    if block.tag == tag("w", "tbl"):
        lines = []
        for row in block.findall("w:tr", NS):
            cells = [table_text(text(c)) for c in row.findall("w:tc", NS)]
            lines.append("| " + " | ".join(cells) + " |")
            if len(lines) == 1:
                lines.append("|" + "---|" * len(cells))
        return "\n".join(lines)
    return "\n".join(lists.prefix(p, sink, loc) + text(p) for p in block.iter(tag("w", "p")))


def word(z, sink):
    lists = Lists(z)
    for part in ("document", "footnotes", "endnotes", "comments"):
        name = f"word/{part}.xml"
        if name in z.namelist():
            word_part(z, name, sink, lists)
    for extra in z.namelist():
        if re.fullmatch("word/(header|footer)[0-9]+[.]xml", extra):
            sink.event(extra, "running-text", "excluded", "Check header or footer in source")
    return any(n.startswith(("word/charts/", "word/diagrams/")) for n in z.namelist())


def elements(z, name, tags):
    with z.open(name) as stream:
        for _, node in ET.iterparse(
            stream, events=("end",), tag=[tag("s", k) for k in tags], resolve_entities=False, no_network=True
        ):
            yield node
            node.clear()
            parent = node.getparent()
            while node.getprevious() is not None:
                del parent[0]


def formats(z):
    from openpyxl.styles.numbers import BUILTIN_FORMATS

    if "xl/styles.xml" not in z.namelist():
        return ["General"]
    root = xml(z, "xl/styles.xml")
    codes = {str(k): v for k, v in BUILTIN_FORMATS.items()}
    for style in root.findall("s:numFmts/s:numFmt", NS):
        codes[style.get("numFmtId")] = style.get("formatCode")
    return [
        codes.get(t.get("numFmtId", "0"), "Unknown format " + str(t.get("numFmtId")))
        for t in root.findall("s:cellXfs/s:xf", NS)
    ] or ["General"]


def strings(z, db):
    db.execute("CREATE TABLE cells(id INTEGER PRIMARY KEY, value TEXT)")
    if "xl/sharedStrings.xml" in z.namelist():
        rows = elements(z, "xl/sharedStrings.xml", ["si"])
        db.executemany("INSERT INTO cells VALUES (?,?)", enumerate(rich_text(node) for node in rows))


def rich_text(node):
    return "".join(t.text or "" for t in node.iter(tag("s", "t"))
                   if t.getparent().tag != tag("s", "rPh"))


def workbook(z, sink):
    import sqlite3
    from contextlib import closing

    book = xml(z, "xl/workbook.xml")
    refs = relationships(z, "xl/workbook.xml")
    props = book.find("s:workbookPr", NS)
    calendar = "1904" if props is not None and props.get("date1904") in ("true", "1") else "1900"
    names = [
        dict(
            name=e.get("name"), localSheetId=e.get("localSheetId"), hidden=e.get("hidden"), definition=e.text
        )
        for e in book.findall("s:definedNames/s:definedName", NS)
    ]
    if book.find("s:externalReferences", NS) is not None:
        sink.event(
            "Workbook", "external-link", "unsupported", "Inspect external dependencies. No links refreshed."
        )
    temp = sink.stage / "temp"
    temp.mkdir(exist_ok=True)
    dbfile = temp / ("strings-" + os.urandom(6).hex() + ".db")
    with (
        closing(sqlite3.connect(dbfile)) as db,
        (sink.stage / "cells.jsonl").open("w", encoding="utf8") as log,
    ):
        strings(z, db)
        meta = dict(
            record="workbook",
            names=names,
            date_system=calendar,
            external_links="unavailable/unverified; not refreshed",
        )
        record_cell(sink, log, "Workbook definitions", meta)
        for sheet in book.findall("s:sheets/s:sheet", NS):
            name = sheet.get("name")
            if sheet.get("state", "visible") != "visible":
                sink.event(name, "hidden-sheet", "excluded", "Hidden tab")
                continue
            sink.emit("Sheet " + name, f"\n# Sheet {name}\n")
            path = refs[sheet.get(tag("r", "id"))]
            tab = Worksheet(name, sink, log, db, formats(z), calendar)
            tab.write(elements(z, path, ["col", "c"]))
    dbfile.unlink()
    return any(n.startswith("xl/drawings/drawing") for n in z.namelist())


def record_cell(sink, log, locator, record):
    line = json.dumps(record, ensure_ascii=False)
    print(line, file=log)
    sink.emit(locator, line + "\n", record["record"])


class Worksheet:
    def __init__(self, title, sink, log, db, styles, calendar):
        self.title, self.sink, self.log, self.db = title, sink, log, db
        self.styles, self.calendar = styles, calendar
        self.hidden = []
        self.formulas = {}

    def write(self, items):
        from openpyxl.utils import coordinate_to_tuple

        for cell in items:
            if cell.tag == tag("s", "col"):
                if cell.get("hidden") in ("1", "true"):
                    self.hidden.append((int(cell.get("min")), int(cell.get("max"))))
                    self.sink.event(self.title, "hidden-columns", "excluded", str(self.hidden[-1]))
                continue
            col = coordinate_to_tuple(cell.get("r"))[1]
            loc = self.title + "!" + cell.get("r")
            if cell.getparent().get("hidden") in ("1", "true") or any(x <= col <= y for x, y in self.hidden):
                self.sink.event(loc, "hidden-cell", "excluded", "Hidden row or column")
                continue
            record_cell(self.sink, self.log, loc, self.record(cell, loc))

    def formula(self, node, address, loc):
        from openpyxl.formula.translate import Translator

        if node is None:
            return None
        number = node.get("si")
        if node.text:
            text = "=" + node.text
            if node.get("t") == "shared":
                self.formulas[number] = (text, address)
            return text
        if node.get("t") == "shared" and number in self.formulas:
            text, base = self.formulas[number]
            return Translator(text, origin=base).translate_formula(address)
        self.sink.event(loc, "formula", "unsupported", "Check original formula and reference scope")
        return None

    def record(self, cell, loc):
        address = cell.get("r")
        kind = cell.get("t", "n")
        raw = cell.findtext("s:v", None, NS)
        f = cell.find("s:f", NS)
        result = "recorded literal"
        if f is not None:
            result = "cached/unverified" if raw not in ("", None) else "unavailable"
        elif kind == "s":
            raw = self.db.execute("SELECT value FROM cells WHERE id=?", (int(raw),)).fetchone()[0]
        elif kind == "inlineStr":
            raw = rich_text(cell)
        fmt = self.styles[int(cell.get("s", 0))]
        if fmt.startswith("Unknown format "):
            self.sink.event(loc, "format", "unsupported", fmt)
        return dict(
            record="cell",
            sheet=self.title,
            address=address,
            type=kind,
            recorded_value=raw,
            number_format=fmt,
            date_system=self.calendar,
            formula=self.formula(f, address, loc),
            formula_metadata=dict(f.attrib) if f is not None else None,
            result_status=result,
            blank=f is None and raw is None,
        )
