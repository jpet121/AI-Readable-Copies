"""Export verified generations as readable text, local assets, and provenance."""
from pathlib import Path
from bisect import bisect_left
from urllib.parse import unquote, urlsplit, quote
import hashlib
import json
import os
import re
import shutil
import sys
import unicodedata

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from copies.store import safe, bundle_ok, read, atomic, NonReady, require
from copies.chunks import make_chunks, encoding, digest_file

RESERVED = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1, 10)], *[f"LPT{i}" for i in range(1, 10)]}
PART_HEADER = "# {label}\n\nPart {number} of {total}. See [Conversion Notes](Conversion%20Notes.md).\n\n"


def clean_label(filename):
    value = Path(filename).stem.replace("_", " ").strip()
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", value)
    value = re.sub(r"\s+", " ", unicodedata.normalize("NFC", value))
    value = value.strip(" .")[:96].rstrip(" .") or "Untitled Document"
    if value.split(".")[0].upper() in RESERVED:
        value = "Document - " + value
    return value


def allocate_label(base, used_labels):
    used = {label.casefold() for label in used_labels}
    base = clean_label(base + ".document")
    candidate = base
    number = 2
    while candidate.casefold() in used:
        suffix = f" ({number})"
        candidate = base[:96 - len(suffix)].rstrip() + suffix
        number += 1
    return candidate


def _fragments(block, encoder, budget):
    text = block["text"]
    spans = [(-1, -1), *((match.start(), match.end()) for match in re.finditer(r'!\[[^\]\n]*\]\(([^\n]+?)\)', text))]
    start = 0
    number = 0
    while start < len(text):
        end = min(len(text), start + 16000)
        low, high = end, end
        if len(encoder.encode(text[start:end], disallowed_special=())) > budget:
            low = start + 1
        while low < high:
            middle = (low + high + 1) // 2
            if len(encoder.encode(text[start:middle], disallowed_special=())) <= budget:
                low = middle
            else:
                high = middle - 1
        end = low
        left, right = spans[bisect_left(spans, (end,)) - 1]
        if left < end < right:
            end = left if left > start else right
        require(len(encoder.encode(text[start:end], disallowed_special=())) <= budget,
                "One image reference cannot fit export part budget")
        require(end > start, "Cannot split export text safely")
        fragment = {**block, "id": block["id"] + ":export:" + str(number),
                    "text": text[start:end], "original_block_id": block["id"],
                    "original_text_start": start}
        yield fragment
        number += 1
        start = end


def _copy_asset(assets, images, target, asset_map, page_counts):
    parsed = urlsplit(target)
    require(not any((parsed.scheme, parsed.netloc, parsed.query, parsed.fragment)), "Unexpected nonlocal image reference")
    value = unquote(parsed.path)
    require(value.startswith("../assets/"), "Unexpected image path: " + target)
    relative = value[len("../assets/"):]
    path = Path(relative)
    require(not any((path.is_absolute(), ".." in path.parts, ":" in relative, "\\" in relative)), "Escaping image path refused")
    source = safe(assets, assets / path)
    require(source.is_file(), "Missing/escaping image")
    require(source.resolve().is_relative_to(assets.resolve()), "Missing/escaping image")
    key = path.as_posix()
    if key not in asset_map:
        match = re.match(r"page-(\d+)(?:/|\.)", key)
        page = int(match.group(1)) if match else None
        if page is not None and "/" not in key:
            name = f"Page {page:05}{source.suffix.lower()}"
        else:
            number = page_counts.get(page, 0) + 1
            page_counts[page] = number
            name = f"Image {len(asset_map) + 1:05}"
            if page is not None:
                name = f"Page {page:05} - Image {number:02}"
            name += source.suffix.lower()
        destination = images / name
        require(not destination.exists(), "Image-name collision")
        shutil.copy2(source, destination)
        require(digest_file(source) == digest_file(destination), "Export image copy failed verification")
        asset_map[key] = "images/" + name
    return quote(asset_map[key], safe="/")


def _export_text(bundle, stage, label, token_limit, ceiling):
    transformed = stage / "Details/blocks.jsonl"
    expected = hashlib.sha256()
    asset_map = {}
    page_counts = {}
    encoder = encoding()
    with (bundle / "blocks.jsonl").open(encoding="utf-8") as source, transformed.open("w", encoding="utf-8", newline="") as output:
        for line in source:
            block = json.loads(line)
            block["text"] = re.sub(r'(!\[[^\]\n]*\]\()([^\n]+?)(\))',
                lambda match: match[1] + _copy_asset(bundle / "assets", stage / "images", match[2], asset_map, page_counts) + match[3], block["text"])
            expected.update(block["text"].encode())
            for fragment in _fragments(block, encoder, ceiling - 64):
                output.write(json.dumps(fragment, ensure_ascii=False) + "\n")
    work = stage.parent / (stage.name + "-split")
    total = make_chunks(transformed, work / "chunks", ceiling)["chunk_count"]
    parts = []
    actual = hashlib.sha256()
    with (work / "chunks.jsonl").open(encoding="utf-8") as source, (stage / "Details/parts.jsonl").open("w", encoding="utf-8") as index:
        for number, line in enumerate(source, 1):
            item = json.loads(line)
            with (work / item["path"]).open(encoding="utf-8", newline="") as chunk_file:
                value = chunk_file.read()
            body = value[item["header_chars"]:]
            filename = label + (f" - Part {number:02}" if total > 1 else "") + ".md"
            header = PART_HEADER.format(label=label, number=number, total=total)
            text = header + body
            count = len(encoder.encode(text, disallowed_special=()))
            require(count <= token_limit, "Final titled Markdown exceeds token limit; stage retained")
            (stage / filename).write_text(text, encoding="utf-8", newline="")
            actual.update(body.encode())
            item.update(path=filename, tokens=count, header_chars=len(header), sha256=digest_file(stage / filename))
            index.write(json.dumps(item, ensure_ascii=False) + "\n")
            parts.append({"path": filename, "tokens": count})
    require(actual.hexdigest() == expected.hexdigest(), "Export parts failed exact transformed-body reconstruction")
    return parts, actual.hexdigest(), asset_map


def _append_sidecars(notes, sidecars):
    notes.extend(["## Supporting data", ""])
    descriptions = {"feature-inventory.jsonl": "Located content inventory: omissions, hidden-content handling, and review findings",
                    "result.json": "Extraction result and limitations summary" +
                                   (" (see Content Inventory for individual findings)" if "feature-inventory.jsonl" in sidecars else ""),
                    "cells.jsonl": "Canonical workbook cells, formulas, recorded results and definitions"}
    for original, relative in sidecars.items():
        notes.append("- [" + descriptions[original] + "](" + quote(relative, safe="/") + ").")
    if "cells.jsonl" in sidecars:
        notes.extend(["", "Treat workbook results as recorded/cached or unavailable, not freshly recalculated.",
                      "Read relevant addressed ranges in Workbook Cells.jsonl; the entire file is not a single 200K-token chunk."])
    notes.append("")


def _conversion_notes(label, input_name, entry, historical, sidecars, quality_notes):
    status = "previously converted, preserved historical result" if historical else entry["status"]
    notes = ["# Conversion Notes — " + label, "",
             "Read numbered Markdown parts in order. Keep local image files beside the text; image links resolve within this folder.", "",
             "Open the [original Input copy](../../Input/" + quote(input_name, safe="") + "). Format: " + Path(input_name).suffix.lower().lstrip(".").upper() + ".", "",
             "Status: " + status + ".", "", "Saved engine state: " + entry["status"] + ".", "",
             "Distinguish structural completeness from text and visual fidelity. Compare uncertain material with the original or linked visuals.", "",
             "Read exported text as the saved extracted blocks, with readable image paths and part headings.",
             "Inspect page/slide images for exact code, tables, diagrams, formatting, and wording absent from searchable text.", ""]
    if sidecars:
        _append_sidecars(notes, sidecars)
    if entry.get("reason"):
        notes.extend(["Saved limitations: " + entry["reason"], ""])
    if quality_notes:
        notes.extend(["## Recorded original-versus-output findings", ""])
        notes.extend("- PDF page " + str(item["page"]) + ": " + item["finding"] for item in quality_notes)
        notes.append("")
    notes.extend(["Find source/profile identifiers and technical provenance in Details.",
                  "Treat historical exports as preserved results, without fresh preparation under the current engine profile.",
                  "Keep originals, previous generations, and checkpoints preserved.", ""])
    return "\n".join(notes)


def _export_record(root, activity, entry, stage, label, input_name, historical, parts, asset_map, sidecars, body_digest, token_limit):
    record = {
        "schema": 1,
        "packaging_version": 3,
        "label": label,
        "input_name": input_name,
        "source_sha256": entry["sha256"],
        "source_extension": Path(input_name).suffix.lower(),
        "engine_activity": activity.relative_to(root).as_posix(),
        "engine_source": entry["path"],
        "engine_bundle": entry["bundle"],
        "engine_profile": entry["profile"],
        "engine_status": entry["status"],
        "historical": historical,
        "parts": parts,
        "images": len(asset_map),
        "image_map": asset_map,
        "sidecars": sidecars,
        "transformed_body_sha256": body_digest,
        "token_limit": token_limit,
    }
    atomic(stage / "Details/provenance.json", record)
    def scan_failed(error):
        raise error

    record["files"] = {}
    for base, _, names in os.walk(stage, onerror=scan_failed):
        for name in names:
            path = Path(base) / name
            if path.is_file():
                record["files"][path.relative_to(stage).as_posix()] = digest_file(path)
    atomic(stage / "Details/export.json", record)
    return record


def export_book(root, activity, entry, stage, label, input_name, *, historical=False, token_limit=200000, quality_notes=None):
    root, activity, stage = Path(root), Path(activity), Path(stage)
    if not 128 <= token_limit <= 200000:
        raise ValueError("Export token limit must be128..200000")
    require(bool(label), "Invalid output book label")
    require(len(label) <= 96, "Invalid output book label")
    require(label == label.strip(" ."), "Invalid output book label")
    require(not re.search(r'[<>:"/\\|?*\x00-\x1f]', label), "Invalid output book label")
    require(label.split(".")[0].upper() not in RESERVED, "Invalid output book label")
    require(not stage.exists(), "Preserve existing export stage")
    stage.mkdir(parents=True)
    (stage / "Details").mkdir()
    (stage / "images").mkdir()
    require(bundle_ok(activity, entry), "Saved conversion integrity failed; preserved without export")
    bundle = safe(activity, activity / entry["bundle"])
    reserve_header = PART_HEADER.format(label=label, number=999999999, total=999999999)
    reserve = len(encoding().encode(reserve_header, disallowed_special=())) + 64
    ceiling = token_limit - reserve
    require(ceiling >= 96, "Title/header cannot fit requested text budget")
    parts, actual, asset_map = _export_text(bundle, stage, label, token_limit, ceiling)
    sidecars = {}
    names = [("feature-inventory.jsonl", "Details/Content Inventory.jsonl"),
             ("result.json", "Details/Extraction Result.json"), ("cells.jsonl", "Workbook Cells.jsonl")]
    for original, relative in names:
        source = safe(bundle, bundle / original, False)
        if not source.exists():
            require(original != "cells.jsonl" or Path(input_name).suffix.lower() != ".xlsx",
                    "Workbook canonical cell data is missing; output was not published")
            continue
        destination = stage / relative
        shutil.copy2(source, destination)
        require(digest_file(source) == digest_file(destination), "Document sidecar copy failed verification")
        sidecars[original] = relative
    notes = _conversion_notes(label, input_name, entry, historical, sidecars, quality_notes)
    (stage / "Conversion Notes.md").write_text(notes, encoding="utf-8")
    return _export_record(root, activity, entry, stage, label, input_name, historical, parts, asset_map, sidecars, actual, token_limit)


def export_matches(root, folder, record):
    folder = Path(folder)
    if not folder.is_dir():
        return False
    try:
        safe(root, folder)
        export = safe(root, folder / "Details/export.json")
        require(read(export) == record, "Export metadata differs from its saved record")
        expected = {**record["files"], "Details/export.json": digest_file(export)}
        actual = {}
        def scan_failed(error):
            raise error

        for base, directories, files in os.walk(folder, followlinks=False, onerror=scan_failed):
            for name in directories:
                safe(root, Path(base) / name)
            for name in files:
                relative = (Path(base) / name).relative_to(folder).as_posix()
                path = safe(root, Path(base) / name)
                require(relative in expected, "Export contains an added file")
                actual[relative] = digest_file(path)
        return actual == expected
    except (OSError, ValueError, NonReady):
        return False
