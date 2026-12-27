"""One isolated page per local OCR operation with a committed page cursor."""

import shutil
import tempfile
from pathlib import Path

import pypdfium2 as engine
from pypdfium2 import raw

from .convert import relocate_pdf_images
from .store import require, safe


def make_processor(request):
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(
        do_ocr=True,
        enable_remote_services=False,
        allow_external_plugins=False,
        artifacts_path=Path(request["root"]) / "models/docling",
        generate_picture_images=True,
        generate_page_images=True,
        ocr_options=RapidOcrOptions(backend="onnxruntime", lang=["en"]),
    )
    pdf = PdfFormatOption(backend=PyPdfiumDocumentBackend, pipeline_options=options)
    return DocumentConverter(format_options={InputFormat.PDF: pdf})


def convert(request, sink, processor=None):
    if processor is None:
        processor = make_processor(request)
    with engine.PdfDocument(request["source"]) as document:
        done = sink.saved.get("units", 0)
        require(0 <= done <= len(document) and len(document), "Invalid PDF or page checkpoint")
        for page_no in range(done + 1, len(document) + 1):
            extract(document, page_no, processor, sink)


def links(page, doc, loc, sink):
    import ctypes

    cursor = ctypes.c_int(0)
    handle = raw.FPDF_LINK()
    while raw.FPDFLink_Enumerate(page.raw, ctypes.byref(cursor), ctypes.byref(handle)):
        action = raw.FPDFLink_GetAction(handle)
        if not action or raw.FPDFAction_GetType(action) != raw.PDFACTION_URI:
            sink.event(loc, "link", "unsupported", "Inspect original link action")
            continue
        n = raw.FPDFAction_GetURIPath(doc.raw, action, None, 0)
        if not 0 < n <= 16384:
            sink.event(loc, "link", "unsupported", "Invalid URI length")
            continue
        buf = ctypes.create_string_buffer(n)
        raw.FPDFAction_GetURIPath(doc.raw, action, buf, n)
        url = buf.value.decode("utf8", "replace")
        yield "\nLink recorded as text: " + url + "\n"


def extract(doc, n, processor, sink):
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import ContentLayer, ImageRefMode

    loc = f"Page {n}"
    temp = sink.stage / "temp"
    temp.mkdir(exist_ok=True)
    one = temp / f"{n}.pdf"
    with engine.PdfDocument.new() as subset:
        subset.import_pages(doc, [n - 1])
        subset.save(one)
    outcome = processor.convert(one, raises_on_error=True)
    if outcome.status != ConversionStatus.SUCCESS or outcome.errors:
        sink.event(loc, "converter-status", "uncertain", "Review conversion errors")
    view = Path(tempfile.mkdtemp(dir=sink.stage.parents[1]))
    md = view / "page.md"
    outcome.document.save_as_markdown(
        md,
        artifacts_dir=view / "assets",
        image_mode=ImageRefMode.REFERENCED,
        included_content_layers=set([ContentLayer.BODY, ContentLayer.FURNITURE, ContentLayer.NOTES]),
    )
    content = relocate_pdf_images(md.read_text(encoding="utf8"), md, view)
    for i, picture in enumerate(sorted((view / "assets").glob("*"))):
        require(picture.suffix == ".png", "Unexpected file in image export")
        dest = sink.assets / f"p{n:05}-{i:05}.png"
        safe(view, picture).replace(safe(sink.stage, dest, False))
        content = content.replace(f"](../assets/{picture.name})", f"](../assets/{dest.name})")
    if not content.strip():
        sink.event(loc, "text", "uncertain", "No readable text")
    finish(doc, n, content, sink)
    shutil.rmtree(view, ignore_errors=True)
    try:
        one.unlink()
    except PermissionError:
        pass


def finish(doc, n, content, sink):
    loc = f"Page {n}"
    name = f"page-{n:05}.png"
    page = doc[n - 1]
    try:
        page.render(scale=1.5).to_pil().save(sink.assets / name)
        refs = "".join(links(page, doc, loc, sink))
    finally:
        page.close()
    sink.event(loc, "text-and-visual", "included", "Local OCR and layout. Verify the whole-page image.")
    sink.emit(loc, f"\n# {loc}\n{content}\n{refs}\n![Whole page {n}](../assets/{name})\n", "page")
