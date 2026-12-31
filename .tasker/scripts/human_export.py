"""Build a self-contained export. Keep the mapping to each input block."""

import hashlib
import json
import re
import shutil
from pathlib import Path
from urllib.parse import quote, unquote

from copies.chunks import encoding
from copies.store import NonReady, atomic, bundle_ok, digest_file, read, require, safe

LINK = re.compile(r"(!\[[^\n\]]*\]\()\.\./assets/([^\n)]+)\)")


def clean_label(name):
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.rsplit(".", 1)[0]).strip(" .") or "Document"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", title.split(".")[0], re.I):
        title = "_" + title
    if title.casefold() in {"conversion notes", "conversion summary", "images", "details"}:
        title += " document"
    return title.encode("utf-16-le")[:200].decode("utf-16-le", "ignore").rstrip(" .")


def allocate_label(title, used=(), *, occupied=None):
    if occupied is None:
        occupied = {s.casefold() for s in used}
    label = title
    number = 1
    while label.casefold() == "conversion summary.md" or label.casefold() in occupied:
        number += 1
        label = f"{title} ({number})"
    return label


def files(folder):
    result = {}
    for path in folder.rglob("*"):
        safe(folder, path)
        name = path.relative_to(folder).as_posix()
        if path.is_file() and name != "Details/export.json":
            result[name] = digest_file(path)
    return result


def export_matches(root, folder, record):
    try:
        safe(root, folder)
        return files(folder) == record["files"] and read(folder / "Details/export.json") == record
    except (OSError, NonReady, KeyError, ValueError):
        return False


class Export:
    def __init__(self, stage, bundle, label, limit):
        self.stage, self.bundle, self.label, self.limit = stage, bundle, label, limit
        self.parts = []
        self.images = {}
        self.body = hashlib.sha256()
        self.encoder = encoding()
        self.header = f"# {label}\n\n[Conversion Notes](Conversion%20Notes.md)\n\n"
        self.reset_part()
        require(32 <= limit <= 200000, "Invalid token limit")

    def image(self, match):
        key = unquote(match[2])
        source = safe(self.bundle / "assets", self.bundle / "assets" / key)
        if key not in self.images:
            page = re.match(r"page-(\d+)", key)
            number = len(self.images) + 1
            prefix = f"Page {page[1]}" if page else f"Image {number:05}"
            target = self.stage / "images" / (prefix + source.suffix)
            if target.exists():
                target = target.with_name(f"{prefix} - Image {number}{source.suffix}")
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, target)
            self.images[key] = target.relative_to(self.stage).as_posix()
        return match[1] + quote(self.images[key]) + ")"

    def commit(self, index):
        if not self.text:
            return
        number = len(self.parts) + 1
        file = self.label + ("" if number == 1 else f" - {number:05}") + ".md"
        data = self.header + self.text
        tokens = len(self.encoder.encode_ordinary(data))
        require(tokens <= self.limit, "Part exceeds token limit")
        (self.stage / file).write_bytes(data.encode())
        self.parts.append(dict(path=file, tokens=tokens))
        record = dict(
            path=file,
            tokens=tokens,
            header_chars=len(self.header),
            segments=self.segments,
            sha256=digest_file(self.stage / file),
        )
        print(json.dumps(record), file=index)
        self.reset_part()

    def reset_part(self):
        self.text = ""
        self.segments = []
        self.bytes_used = len(self.header.encode())

    def add(self, block, index):
        body = block["text"]
        self.body.update(body.encode())
        pos = 0
        while pos < len(body):
            end = min(pos + 8192, len(body))
            if len(self.segments) >= 64 and self.bytes_used + len(body[pos:end].encode()) > self.limit:
                self.commit(index)
            while end > pos and not self.fits(body[pos:end]):
                end = (pos + end) // 2
            for match in re.finditer(r"!\[[^\n\]]*\]\([^)]+\)", body[pos:]):
                if match.start() < end - pos < match.end():
                    end = pos + match.start()
                    break
            if end == pos or len(self.segments) >= 2048:
                require(self.text, "Image link or title too long")
                self.commit(index)
                continue
            self.segments.append(
                dict(
                    block_id=block["id"],
                    source_start=pos,
                    source_end=end,
                    chunk_start=len(self.text),
                    chunk_end=len(self.text) + end - pos,
                    locator=block["locator"],
                    kind=block["kind"],
                    continued=pos > 0 or end < len(body),
                )
            )
            self.bytes_used += len(body[pos:end].encode())
            self.text += body[pos:end]
            pos = end
            if end < len(body):
                self.commit(index)

    def fits(self, fragment):
        if self.bytes_used + len(fragment.encode()) <= self.limit:
            return True
        return len(self.encoder.encode_ordinary(self.header + self.text + fragment)) <= self.limit

    def transform(self):
        details = self.stage / "Details"
        with (
            (self.bundle / "blocks.jsonl").open(encoding="utf8") as src,
            (details / "blocks.jsonl").open("w", encoding="utf8") as dst,
            (details / "parts.jsonl").open("w", encoding="utf8") as index,
        ):
            for row in src:
                block = json.loads(row)
                block.update(
                    original_block_id=block["id"],
                    original_text_start=0,
                    text=LINK.sub(self.image, block["text"]),
                )
                require("../assets/" not in block["text"], "Unresolved image")
                print(json.dumps(block), file=dst)
                self.add(block, index)
            self.commit(index)
        require(self.parts, "No readable text")


def export_book(root, activity, entry, stage, label, input_name, *, historical=False, token_limit=200000):
    require(bundle_ok(activity, entry), "Bundle failed validation")
    bundle = safe(activity, activity / entry["bundle"])
    safe(root, stage, False)
    details = stage / "Details"
    details.mkdir(parents=True)
    job = Export(stage, bundle, label, token_limit)
    job.transform()
    ext = Path(input_name).suffix.lower()
    for key, file in [
        ("feature-inventory.jsonl", "Content Inventory.jsonl"),
        ("result.json", "Extraction Result.json"),
    ]:
        shutil.copyfile(bundle / key, details / file)
    status = "historical" if historical else entry["status"]
    note = f"# Conversion Notes\n\nStatus: {status}. Format: {ext[1:].upper()}.\n\n[Source](../../Input/{quote(input_name)})\n"
    note += "\n[Content inventory](Details/Content%20Inventory.jsonl) · [Extraction details](Details/Extraction%20Result.json)\n"
    note += "Review tables, images and OCR against the original. Links can point to a newer input. Compare SHA-256 with Details/provenance.json.\n"
    note += "\n".join(read(bundle / "result.json")["limitations"])
    if ext == ".xlsx":
        require((bundle / "cells.jsonl").is_file(), "Workbook canonical cell data is missing")
        shutil.copyfile(bundle / "cells.jsonl", stage / "Workbook Cells.jsonl")
        note += "\n[Workbook cells](Workbook%20Cells.jsonl) were not freshly recalculated."
    (stage / "Conversion Notes.md").write_text(note, encoding="utf8")
    record = dict(
        schema=1,
        label=label,
        parts=job.parts,
        input_name=input_name,
        source_extension=ext,
        source_sha256=entry["sha256"],
        engine_profile=entry["profile"],
        engine_status=entry["status"],
        engine_bundle=entry["bundle"],
        historical=historical,
        images=len(job.images),
        image_map=job.images,
        transformed_body_sha256=job.body.hexdigest(),
        token_limit=token_limit,
    )
    atomic(details / "provenance.json", record)
    record["files"] = files(stage)
    atomic(details / "export.json", record)
    return record
