"""Produce bounded, located content and a separate review inventory."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from urllib.request import url2pathname

import pypdfium2 as pdfium

from .chunks import make_chunks, write_master
from .office import ET, NS, hidden, presentation, word, workbook, xml
from .office import tag as tag, strip_private
from .store import NonReady, atomic, read, require, safe, validated_runtime_settings


class Sink:
    def __init__(self, stage, resume_pages=False):
        self.stage = Path(stage)
        self.assets = self.stage / "assets"
        safe(self.stage, self.assets, False).mkdir(exist_ok=True)
        self.record = safe(self.stage, self.stage / "extraction-progress.json", False)
        self.saved = read(self.record, missing={}) if resume_pages else {}
        self.limitations = self.saved.get("limitations", [])
        self.streams = []
        self.rendered = False
        for name in ["blocks.jsonl", "feature-inventory.jsonl"]:
            path = safe(self.stage, self.stage / name, False)
            fd = path.open("r+b" if path.exists() else "w+b")
            pos = self.saved.get(name, 0)
            require(pos <= path.stat().st_size, "Missing checkpoint data")
            fd.seek(pos)
            fd.truncate()
            self.streams.append(fd)

    def event(self, locator, kind, disposition, detail):
        if disposition in ("unsupported", "uncertain"):
            self.limitations.append(locator + ": " + detail)
        row = dict(locator=locator, kind=kind, disposition=disposition, detail=detail)
        self.streams[1].write((json.dumps(row, ensure_ascii=False) + "\n").encode())

    def emit(self, locator, text, kind="text"):
        number = self.saved.get("units", 0) + 1
        for offset in range(0, len(text), 65536):
            item = dict(
                id=f"{number}:{offset}", locator=locator, text=text[offset : offset + 65536], kind=kind
            )
            self.streams[0].write((json.dumps(item, ensure_ascii=False) + "\n").encode())
        self.saved.update(units=number, last_locator=locator, limitations=self.limitations)
        for fd in self.streams:
            fd.flush()
            self.saved[Path(fd.name).name] = fd.tell()
        if kind == "page":
            atomic(self.record, self.saved)

    def finish(self):
        for fd in self.streams:
            fd.close()
        atomic(self.record, self.saved)


def filter_package(source, target):
    with zipfile.ZipFile(source) as z, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as out:
        for name in z.namelist():
            require(not name.lower().endswith("vbaproject.bin"), "Macros are unsupported")
            if not name.endswith((".xml", ".rels")):
                with z.open(name) as src, out.open(name, "w") as dst:
                    shutil.copyfileobj(src, dst)
                continue
            node = xml(z, name)
            for link in node.xpath('//*[@TargetMode="External"]'):
                link.getparent().remove(link)
            for shape in hidden(node):
                shape.getparent().remove(shape)
            list(strip_private(node))
            out.writestr(name, ET.tostring(node, encoding="UTF-8", xml_declaration=True))


def render_office(source, sink, root, slides=None):
    stage = sink.stage
    base = stage.parents[1] if stage.parent.name == "staging" else stage
    profile = Path(tempfile.mkdtemp(dir=base))
    (profile / "user").mkdir()
    setting = '<oor:items xmlns:oor="http://openoffice.org/2001/registry"><item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item></oor:items>'
    (profile / "user/registrymodifications.xcu").write_text(setting)
    output = stage / "temp/visual"
    output.mkdir(parents=True, exist_ok=True)
    filtered = output / ("safe" + source.suffix)
    filter_package(source, filtered)
    renderer = validated_runtime_settings()["renderer"]
    export = (
        'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"false"}}'
        if slides
        else "pdf"
    )
    cmd = [
        str(renderer),
        "-env:UserInstallation=" + profile.resolve().as_uri(),
        "-env:CrashDumpEnable=false",
        "--headless",
        "--norestore",
        "--nodefault",
        "--convert-to",
        export,
        "--outdir",
        str(output),
        str(filtered),
    ]
    env = os.environ.copy()
    if os.name == "posix":
        env["PATH"] = os.defpath
    pdf = filtered.with_suffix(".pdf")
    if pdf.exists():
        pdf.rename(output / (os.urandom(8).hex() + ".pdf"))
    run = subprocess.run(cmd, timeout=120, capture_output=True, text=True, env=env)
    if run.returncode or not pdf.is_file():
        (profile / "diagnostics.txt").write_text(
            str(getattr(run, "stderr", "")) + "\n" + str(getattr(run, "stdout", "")), encoding="utf8"
        )
        sink.event("Office", "render", "unsupported", "Check LibreOffice")
        return
    render_pages(pdf, sink, slides)
    if sink.rendered:
        path = str(profile.resolve())
        shutil.rmtree(("\\\\?\\" if os.name == "nt" else "") + path, ignore_errors=True)


def render_pages(pdf, sink, slides):
    with pdfium.PdfDocument(pdf) as doc:
        if not len(doc):
            sink.event("Office", "render", "unsupported", "No pages rendered")
            return
        pairs = slides or [(i + 1, f"Page {i + 1}") for i in range(len(doc))]
        for n, loc in pairs:
            if n > len(doc):
                sink.event(loc, "render", "unsupported", "Missing page")
                continue
            asset = sink.assets / f"office-render-{n:05}.png"
            page = doc[n - 1]
            page.render(scale=2).to_pil().save(asset)
            page.close()
            sink.event(loc, "render", "included", "Rendered page, verify original")
            sink.emit(loc, f"\n![Rendered {loc}](../assets/{asset.name})\n", "visual")
            sink.rendered = True


def relocate_pdf_images(value, markdown_path, stage):
    def relocate(match):
        uri = urlsplit(match[2])
        require(uri.scheme in ("file", "") and uri.netloc in ("", "localhost"), "Nonlocal asset")
        path = Path(url2pathname(uri.path)) if uri.scheme else markdown_path.parent / unquote(uri.path)
        # Windows may expand a short temporary path when resolving the image URI.
        assets = safe(stage, stage / "assets").resolve()
        actual = safe(assets, path.resolve())
        require(actual.is_file(), "Invalid asset")
        return match[1] + "../assets/" + quote(actual.relative_to(assets).as_posix()) + ")"

    return re.sub(r"(!\[[^\]]*\]\()([^)]+)\)", relocate, value)


def run(request, processor=None):
    params = read(request) if processor is None else request
    stage = Path(params["stage"])
    path = Path(params["source"])
    kind = path.suffix.lower()
    sink = Sink(stage, kind == ".pdf")
    try:
        if kind == ".pdf":
            from .pdf import convert

            convert(params, sink, processor)
        else:
            with zipfile.ZipFile(path) as z:
                for entry in z.infolist():
                    if entry.flag_bits & 1 or entry.filename.lower().endswith("vbaproject.bin"):
                        raise NonReady("Encrypted packages and macros are unsupported")
                    if "/embeddings/" in entry.filename and not entry.filename.lower().endswith(".xlsx"):
                        sink.event(entry.filename, "embedded-object", "unsupported", "Review in original")
                render = {".docx": word, ".pptx": presentation, ".xlsx": workbook}[kind](z, sink)
            if render:
                render_office(path, sink, params["root"], render if kind == ".pptx" else None)
    finally:
        sink.finish()
    cfg = params["config"]
    summary = make_chunks(stage / "blocks.jsonl", stage / "chunks", cfg["chunk_max_tokens"], cfg["encoding"])
    write_master(stage, params["source_name"], summary, sink.limitations)
    result = dict(
        schema=1,
        complete=bool(summary["chunk_count"]) and not sink.limitations,
        limitations=sink.limitations,
        chunks=summary,
        description=params["source_name"],
    )
    atomic(stage / "result.json", result)
    return result
