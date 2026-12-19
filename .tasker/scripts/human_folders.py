"""Convert supported root Input files into readable named Output folders."""
from pathlib import Path
from datetime import datetime, timezone
from urllib.parse import quote
from contextlib import contextmanager
import argparse
import re
import os
import shutil
import sys
import threading
import time
import uuid

sys.dont_write_bytecode = True
PROGRAM_ROOT = Path(__file__).resolve().parents[1]
ROOT = PROGRAM_ROOT.parent if PROGRAM_ROOT.name == ".tasker" else PROGRAM_ROOT
sys.path.insert(0, str(PROGRAM_ROOT / "src"))
from copies import core
from copies.store import safe, read, atomic, load_catalog, signature, stamp, NonReady, require
from copies.chunks import digest_file
from human_export import clean_label, allocate_label, export_book, export_matches

MAX_PREPARE_PASSES = 12
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".pptx"}
SUPPORTED_LABEL = "PDF (.pdf), Word (.docx), Excel (.xlsx), PowerPoint (.pptx)"


def internal(root, relative=""):
    root = Path(root)
    program = root / ".tasker" if (root / ".tasker/scripts/human_folders.py").is_file() else root
    return program / relative


def relocated(root, relative):
    path = Path(relative)
    if path.parts and path.parts[0] in ("build", ".runtime", "activities"):
        return internal(root, path)
    return Path(root) / path


def dirs(root):
    core.validate_location(root)
    paths = [Path(root) / "Input", Path(root) / "Output",
             internal(root, ".runtime/human/staging"), internal(root, "build/human-history")]
    for path in paths:
        safe(root, path, False).mkdir(parents=True, exist_ok=True)


def state(root):
    path = internal(root, ".runtime/human/state.json")
    return read(path) if path.exists() else {"schema": 1, "books": {}, "consents": {}, "pending": None}


def save(root, value):
    atomic(internal(root, ".runtime/human/state.json"), value)


@contextmanager
def run_lock(root):
    path = safe(root, internal(root, ".runtime/human/run.lock"), False)
    with path.open("a+b") as stream:
        if stream.seek(0, 2) == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise NonReady("Convert is already running. Keep that window open; no second run was started.") from error
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def _part_links(root, record):
    links = []
    available = set()
    for number, part in enumerate(record["parts"], 1):
        path = safe(root, Path(root) / "Output" / record["label"] / part["path"], False)
        if not path.is_file():
            continue
        available.add(part["path"])
        title = {1: "Read"}.get(len(record["parts"]), "Part " + str(number))
        target = quote(record["label"] + "/" + part["path"], safe="/")
        links.append("[" + title + "](" + target + ")")
    return links, available


def _summary_status(record, needs_attention, missing, links):
    status = {"ready": "Converted"}.get(record["engine_status"], "Converted with notes")
    if record["historical"]:
        status = "Previous conversion; see notes"
    if needs_attention:
        status = "Previous output retained; needs attention"
    if missing:
        status = "Needs attention" if needs_attention else status
        status += "; Some text parts unavailable" if links else "; Output unavailable"
    return status


def summary_rows(root, saved, problems, visible=None):
    rows = ["# Your converted documents", "",
            "Open a named folder, then its titled Markdown or ordered parts. Keep accompanying images and workbook data together.", "",
            "Read Conversion Notes for limitations. Find provenance in Details.", "",
            "| Document | Text | Status |", "|---|---|---|"]
    for name, record in sorted(saved["books"].items(), key=lambda item: item[1]["label"].casefold()):
        links, available = _part_links(root, record)
        prefix = name + ":"
        needs_attention = any(item.startswith(prefix) and not item.startswith(prefix + " converted with notes;") for item in problems)
        if visible is not None and available:
            visible[name] = available
        missing = len(links) != len(record["parts"])
        status = _summary_status(record, needs_attention, missing, links)
        if not (Path(root) / "Input" / name).exists():
            status += "; Input removed" if missing else "; Input removed, output retained"
            reconcile_consents(root, saved, [name])
        label = record["label"].replace("|", "\\|")
        rows.append("| " + label + " | " + " · ".join(links) + " | " + status + " |")
    rows.extend(["", "Edit originals in Input. Put personal notes outside generated folders.",
                 "Rename edited document folders before requesting replacement. Preserve technical storage; originals and history are never automatically deleted.", ""])
    return rows


def _register_summary(root, saved, archive):
    relative = archive.relative_to(root).as_posix()
    history = saved.setdefault("summary_history", [])
    history.append(relative)
    indexes = saved.setdefault("summary_indexes", {})
    indexes[relative] = saved.get("summary_versions", {})
    for key in list(indexes):
        if key not in history[-3:]:
            del indexes[key]
    print("Previous summary preserved: " + str(archive.relative_to(root)), flush=True)


def _snapshot_files(root, saved, snapshot, *, copying):
    for key, version in saved.get("summary_versions", {}).items():
        label = version.get("label") or saved["books"][key]["label"]
        if copying:
            folder = relocated(root, version["archive"]) if version.get("archive") else Path(root) / "Output" / label
        for part, digest in (version["parts"] | version.get("images", {})).items():
            source = safe(root, folder / part, False) if copying else None
            dest = safe(root, snapshot / label / part, False)
            dest.relative_to(snapshot)
            yield source, dest, digest


def _valid_archive_path(root, archive):
    base = internal(root, "build/human-history/Summaries")
    pattern = r"Conversion Summary - Saved [0-9]{8}T[0-9]{6}-[a-f0-9]{6}\.md"
    return bool(archive.parent.parent == base
                and re.fullmatch("[a-f0-9]{32}", archive.parent.name)
                and re.fullmatch(pattern, archive.name)
                and not archive.exists() and archive.parent.is_dir())


def _reusable_summary(root, saved, archive):
    if not _valid_archive_path(root, archive):
        return False
    for _, path, digest in _snapshot_files(root, saved, archive.parent, copying=False):
        if not digest or not path.is_file() or digest_file(path) != digest:
            return False
    return True


def _copy_part(source, dest, copies):
    with source.open("rb") as src, dest.open("xb") as out:
        try:
            shutil.copyfileobj(src, out, 65536)
        finally:
            try:
                out.flush()
            finally:
                copies.append((dest, os.fstat(out.fileno())))


def _copy_snapshot(root, saved, snapshot, copies):
    for source, dest, digest in _snapshot_files(root, saved, snapshot, copying=True):
        dest.parent.mkdir(parents=True, exist_ok=True)
        _copy_part(source, dest, copies)
        require(digest and digest_file(dest) == digest, "Archived part changed")


def _discard_copies(copies):
    for path, original in reversed(copies):
        try:
            current = path.lstat()
            if (os.path.samestat(original, current) and original.st_size == current.st_size
                    and original.st_ctime_ns == current.st_ctime_ns):
                path.unlink()
        except OSError:
            pass


def _archive_edit(root, saved, target, expected, previous, pending_digest):
    name = "Conversion Summary - Saved " + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6] + ".md"
    reuse = previous is not None and pending_digest == expected and _reusable_summary(root, saved, previous)
    if reuse:
        archive = previous
    else:
        snapshot = safe(root, internal(root, "build/human-history/Summaries") / uuid.uuid4().hex, False)
        snapshot.mkdir(parents=True)
        archive = snapshot / name
    copies = []
    try:
        if not reuse:
            _copy_snapshot(root, saved, snapshot, copies)
        saved["pending_edit_sha256"] = expected
        saved["pending_summary"] = archive.relative_to(root).as_posix()
        save(root, saved)
        target.rename(archive)
    except (Exception, KeyboardInterrupt):
        if not archive.exists():
            _discard_copies(copies)
        raise
    _register_summary(root, saved, archive)
    del saved["pending_summary"]
    del saved["pending_edit_sha256"]


def _recover_summary(root, saved, target):
    previous = None
    pending_digest = saved.pop("pending_edit_sha256", None)
    pending = saved.pop("pending_summary", None)
    if pending:
        previous = safe(root, relocated(root, pending), False)
        if previous.is_file():
            _register_summary(root, saved, previous)
            save(root, saved)
    expected = digest_file(target) if target.exists() else None
    intent = saved.pop("summary_write", None)
    if intent and expected == intent[0]:
        saved["summary_sha256"], saved["summary_versions"] = intent
    if expected and expected != saved.get("summary_sha256"):
        _archive_edit(root, saved, target, expected, previous, pending_digest)
        return None
    return expected


def _saved_part_links(root, version, lines):
    if not version.get("archive"):
        return
    folder = relocated(root, version["archive"])
    for part, digest in version["parts"].items():
        path = safe(root, folder / part, False)
        if path.is_file() and digest and digest_file(path) == digest:
            link = quote("../" + path.relative_to(root).as_posix(), safe="/")
            lines.append("  - [Read saved version](" + link + ")")


def _append_history(root, saved, lines):
    if saved.get("summary_history"):
        lines.extend(["", "Open preserved summary edits:"])
        for previous in saved["summary_history"][-3:]:
            summary_file = safe(root, relocated(root, previous), False)
            if summary_file.is_file():
                target_link = quote("../" + summary_file.relative_to(root).as_posix(), safe="/")
                lines.append("- [Saved summary](" + target_link + ")")
            else:
                lines.append("- Saved summary unavailable")
            for version in saved.get("summary_indexes", {}).get(previous, {}).values():
                _saved_part_links(root, version, lines)


def _summary_version(book, visible):
    files = book.get("files", {})
    return {
        "label": book["label"],
        "images": {path: sha for path, sha in files.items() if path.startswith("images/")},
        "parts": {p["path"]: book["files"].get(p["path"]) for p in book["parts"] if p["path"] in visible},
        "digest": files.get("Details/provenance.json"),
    }


def _publish_summary(root, saved, target, expected, temp, versions):
    generated = digest_file(temp)
    if expected:
        displaced = safe(root, internal(root, "build/human-history/Summaries") / ("Conversion Summary - Saved " + uuid.uuid4().hex + ".md"), False)
        displaced.parent.mkdir(parents=True, exist_ok=True)
        saved["pending_summary"] = displaced.relative_to(root).as_posix()
    saved["summary_write"] = [generated, versions]
    save(root, saved)
    if (digest_file(target) if target.exists() else None) != expected:
        temp.unlink()
        raise OSError("Summary changed during conversion. Retry to preserve edits.")
    try:
        if expected:
            target.rename(displaced)
            if digest_file(displaced) != expected:
                raise OSError("Summary changed during conversion. Retry to preserve edits.")
        with temp.open("rb") as source, target.open("xb") as output:
            shutil.copyfileobj(source, output)
            output.flush()
            os.fsync(output.fileno())
        if expected:
            if digest_file(displaced) == expected:
                displaced.unlink()
            else:
                _register_summary(root, saved, displaced)
            del saved["pending_summary"]
    finally:
        temp.unlink(missing_ok=True)
    del saved["summary_write"]
    saved["summary_versions"] = versions
    saved["summary_sha256"] = generated
    save(root, saved)


def summary(root, saved, problems=None):
    problems = problems or []
    visible = {}
    lines = summary_rows(root, saved, problems, visible)
    if problems:
        lines.extend(["", "## Needs attention", ""] + ["- " + problem for problem in problems])
    target = safe(root, Path(root) / "Output/Conversion Summary.md", False)
    expected = _recover_summary(root, saved, target)
    _append_history(root, saved, lines)
    temp = safe(root, internal(root, ".runtime/human") / ("summary-" + uuid.uuid4().hex + ".tmp"), False)
    with temp.open("x", encoding="utf-8") as output:
        output.write("\n".join(lines))
        output.flush()
        os.fsync(output.fileno())
    versions = {name: _summary_version(book, visible[name])
                for name, book in saved["books"].items() if name in visible}
    _publish_summary(root, saved, target, expected, temp, versions)


def remember_archive(saved, pending, archived):
    if archived:
        previous = pending["previous"]
        versions = [saved.get("summary_versions", {}), *saved.get("summary_indexes", {}).values()]
        digest = previous.get("files", {}).get("Details/provenance.json")
        for entries in versions:
            version = entries.get(previous["input_name"])
            if digest and version and version["digest"] == digest:
                version.setdefault("archive", pending["archive"])


def _previous_archive(root, pending):
    archived = False
    if pending.get("previous") is not None:
        history = safe(root, relocated(root, pending["archive"]), False)
        archived = history.exists()
        require(not pending.get("archived") or archived, "Previous output archive missing. Restore the archive before resuming.")
        if archived:
            require(export_matches(root, history, pending["previous"]),
                    "Previous output archive changed. Restore the archive before resuming.")
    return archived


def recover_publication(root, saved):
    pending = saved.get("pending")
    if not pending:
        return
    record = pending["record"]
    destination = safe(root, Path(root) / "Output" / record["label"], False)
    stage = safe(root, relocated(root, pending["stage"]), False)
    archived = _previous_archive(root, pending)
    if export_matches(root, destination, record):
        remember_archive(saved, pending, archived)
        saved["books"][record["input_name"]] = record
        saved["pending"] = None
        save(root, saved)
        return
    require(export_matches(root, stage, record), "Saved output stage is incomplete or edited. Preserve results; ask Codex to inspect the publication checkpoint.")
    if destination.exists():
        previous = pending.get("previous")
        require(previous is not None, "Output/" + record["label"] + " has your edits or added files. Rename/move that folder, then run again.")
        require(export_matches(root, destination, previous), "Output/" + record["label"] + " has your edits or added files. Rename/move that folder, then run again.")
        archive = safe(root, relocated(root, pending["archive"]), False)
        archive.parent.mkdir(parents=True, exist_ok=True)
        require(not archive.exists(), "Saved output archive already exists. Preserve it and inspect the publication checkpoint.")
        destination.rename(archive)
        archived = True
    if archived and not pending.get("archived"):
        pending["archived"] = True
        save(root, saved)
    stage.rename(destination)
    remember_archive(saved, pending, archived)
    saved["books"][record["input_name"]] = record
    saved["pending"] = None
    save(root, saved)


def publish(root, saved, stage, record):
    previous = saved["books"].get(record["input_name"])
    archive = "build/human-history/" + record["label"] + "/" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    saved["pending"] = {"record": record, "previous": previous,
                        "stage": Path(stage).relative_to(root).as_posix(), "archive": archive}
    save(root, saved)
    recover_publication(root, saved)


def size_consent(path, threshold, previous=None, ask=None):
    observed = stamp(path)
    if observed[2] <= threshold:
        return {"stat": observed, "required": False}
    if previous and previous.get("approved") is True and previous.get("stat") == observed:
        return previous
    require(ask is not None, f"{path.name}: {observed[2]:,} bytes exceeds the {threshold:,}-byte permission threshold. Run Convert.cmd to approve this file.")
    prompt = (f"\nAllow {path.name} ({observed[2]:,} bytes), above the {threshold:,}-byte threshold, for a bounded local conversion attempt?\n"
              f"Each click permits at most {MAX_PREPARE_PASSES} processing passes, each up to 600 seconds.\n"
              "Longer jobs retain checkpoints for another click. Copies, disk space, and memory limits still apply.\n"
              "Approval authorizes an attempt. Type YES to allow: ")
    answer = ask(prompt)
    require(answer.strip() == "YES", path.name + ": permission not given; file was not read or copied.")
    require(stamp(path) == observed, path.name + ": file changed while asking; permission canceled.")
    return {"stat": observed, "required": True, "approved": True,
            "consented_at_utc": datetime.now(timezone.utc).isoformat()}


def unchanged(source, observed, message):
    require(stamp(source) == observed, message)


def import_snapshot(root, activity, source, backend_name, fingerprint, consent):
    unchanged(source, fingerprint["stat"], "Input changed before copying; old results preserved")
    target = safe(activity, activity / "originals" / backend_name, False)
    if target.exists() and target.stat().st_size == fingerprint["bytes"] and digest_file(target) == fingerprint["sha256"]:
        unchanged(source, fingerprint["stat"], "Input changed while checking its saved snapshot")
    else:
        require(shutil.disk_usage(root).free >= fingerprint["bytes"] + 128 * 1024**2, "Not enough local free space for the input snapshot; original preserved")
        temp = safe(root, activity / ".runtime/imports" / uuid.uuid4().hex, False)
        temp.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, temp)
        unchanged(source, fingerprint["stat"], "Input changed during copying; original and old results preserved.")
        require(digest_file(temp) == fingerprint["sha256"], "Input changed during copying; original and old results preserved.")
        if target.exists():
            version = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6] + Path(backend_name).suffix.lower()
            history = safe(root, activity / ".runtime/input-history" / backend_name / version, False)
            history.parent.mkdir(parents=True, exist_ok=True)
            target.rename(history)
        temp.rename(target)
    imported_stat = stamp(target)
    stalls = 0
    for _ in range(MAX_PREPARE_PASSES):
        before = units(activity, backend_name)
        result, code, approved = preparation_pass(activity, source, backend_name,
                                                   fingerprint, consent, imported_stat)
        if approved:
            continue
        entry, stalls = accepted_result(activity, backend_name, result, code,
                                         fingerprint, imported_stat, before, stalls)
        if entry:
            return entry
    raise NonReady("This document reached the bounded processing limit for one click. Run Convert again; saved progress and earlier output remain intact.")


def units(activity, source):
    try:
        entry = next(item for item in load_catalog(activity)["sources"].values() if item["path"] == source)
        key = {"source": source, "revision": entry["revision"], "sha": entry["sha256"], "profile": entry["profile"]}
        bases = [activity / ".runtime/staging" / signature(key)[:32]]
        if entry.get("bundle"):
            bases.append(activity / entry["bundle"])
        counts = [0]
        for base in bases:
            progress = base / "extraction-progress.json"
            if progress.exists():
                counts.append(read(progress)["units"])
        return max(counts)
    except (StopIteration, OSError, ValueError, KeyError, NonReady):
        return 0


prepare_visible = core.prepare


def reconcile_consents(root, saved, names=None):
    changed = False
    selected = saved["consents"].keys() if names is None else saved["consents"].keys() & set(names)
    for name in list(selected):
        previous = saved["consents"][name]
        source = root / "Input" / name
        try:
            safe(root / "Input", source)
            current = stamp(source) if source.is_file() else None
        except (NonReady, OSError, ValueError):
            current = None
        if current is not None and current == previous.get("stat"):
            continue
        saved["consents"].pop(name)
        saved.setdefault("consent_history", []).append({"source": name, "approval": previous,
            "revoked_at_utc": datetime.now(timezone.utc).isoformat(),
            "reason": "Input absent, changed, or incompatible during reconciliation"})
        changed = True
    if changed:
        save(root, saved)


def discover_inputs(root, saved):
    reconcile_consents(root, saved)
    paths = []
    problems = []
    for path in sorted((root / "Input").iterdir(), key=lambda item: item.name.casefold()):
        if path.name.startswith("~$"):
            print("Skipped temporary Office lock file: " + path.name, flush=True)
            continue
        if path.is_dir():
            problems.append(path.name + ": subfolder not processed. Put supported files directly in Input.")
            continue
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            problems.append(path.name + ": unsupported format; left untouched. Use " + SUPPORTED_LABEL + ". Legacy and macro-enabled Office formats are not supported.")
            continue
        paths.append(path)
    return paths, problems


def source_fingerprint(root, saved, activity, source, interactive):
    reconcile_consents(root, saved, [source.name])
    threshold = 50_000_000_000
    settings = None
    if activity.exists():
        settings = core.config(activity)
        threshold = min(threshold, settings["approval_threshold_bytes"])
    ask = input if interactive else None
    consent = size_consent(source, threshold, saved["consents"].get(source.name), ask)
    saved["consents"][source.name] = consent
    save(root, saved)
    fingerprint = core.fingerprint(source, time.monotonic() + 600)
    if consent.get("required"):
        if all((consent.get("sha256"), consent.get("sha256") != fingerprint["sha256"])):
            saved["consents"].pop(source.name, None)
            save(root, saved)
            raise NonReady("Changed file contents were observed. Prior size permission was revoked; run again and approve this version.")
        consent["sha256"] = fingerprint["sha256"]
        save(root, saved)
    old = saved["books"].get(source.name, {})
    profile_matches = old.get("historical") or (
        activity.exists() and old.get("engine_profile") == core.profile(settings))
    reusable = all((profile_matches, old.get("source_sha256") == fingerprint["sha256"])) and (
        export_matches(root, root / "Output" / old["label"], old))
    return fingerprint, consent, reusable


def preparation_pass(activity, source, backend_name, fingerprint, consent, imported_stat):
    stop = threading.Event()
    def monitor():
        last = -1
        while not stop.wait(5):
            count = units(activity, backend_name)
            if count and count != last:
                print("  " + backend_name.rsplit(".", 1)[0] + ": " + str(count) + " processing units saved", flush=True)
                last = count
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        result, code = prepare_visible(activity, backend_name, "manual")
    finally:
        stop.set()
        thread.join(1)
    approvals = [event for event in result.get("events", []) if event.get("approval_required")]
    if not approvals:
        return result, code, False
    require(consent.get("approved"), "Size permission no longer matches this file version. Run again to confirm the current file.")
    unchanged(source, consent["stat"], "Size permission no longer matches this file version. Run again to confirm the current file.")
    unchanged(activity / "originals" / backend_name, imported_stat, "Size permission no longer matches this file version. Run again to confirm the current file.")
    event = approvals[0]
    require(event["source"] == backend_name, "Unexpected size-approval source; preserved for inspection")
    require(event["bytes"] == fingerprint["bytes"], "Unexpected size-approval source; preserved for inspection")
    approved = core.approve(activity, event["confirmation_token"])
    if approved["source_sha256"] != fingerprint["sha256"]:
        core.revoke_if_changed(activity, backend_name)
        raise NonReady("Imported source changed; size permission revoked")
    return result, code, True


def accepted_result(activity, backend_name, result, code, fingerprint,
                    imported_stat, before, stalls):
    entry = next(filter(lambda item: item["path"] == backend_name,
                        load_catalog(activity)["sources"].values()), {})
    require(result.get("status") != "disabled", "Processing is disabled for this request; no new output was published.")
    eligible = all((entry.get("bundle"), entry.get("sha256") == fingerprint["sha256"],
                    entry.get("profile") == core.profile(core.config(activity)))) if entry else False
    selected = next(filter(lambda item: item.get("source") == backend_name,
                           result.get("sources", [])), {})
    catalog = result.get("catalog", {})
    partial = all((entry.get("status") == "partial", code == 10,
                   result.get("status") == "non-ready", selected.get("entry") == entry,
                   catalog.get("index"), catalog.get("manifest")))
    accepted = all((code == 0, result.get("ready"))) if entry.get("status") == "ready" else partial
    if all((eligible, accepted)):
        managed = activity / "originals" / backend_name
        unchanged(managed, imported_stat, "Managed snapshot changed during processing; previous output preserved")
        require(digest_file(managed) == fingerprint["sha256"], "Managed snapshot changed during processing; previous output preserved")
        return entry, stalls
    after = units(activity, backend_name)
    stalls = stalls + 1 if after <= before else 0
    require(code in (0, 10), "Processing needs attention; checkpoints and previous results are preserved.")
    require(stalls < 2, "Processing needs attention; checkpoints and previous results are preserved. " + str(result.get("next_action", "Inspect saved activity state.")))
    require(entry.get("status") not in ("failed", "conflict"), "Processing needs attention; checkpoints and previous results are preserved. " + str(result.get("next_action", "Inspect saved activity state.")))
    print("  Continuing from saved progress...", flush=True)
    return None, stalls


def convert_source(root, saved, source, interactive):
    safe(root / "Input", source)
    activity = internal(root, "activities/easy-button-library")
    old = saved["books"].get(source.name)
    fingerprint, consent, reusable = source_fingerprint(root, saved, activity, source, interactive)
    if reusable:
        print("Already available: " + old["label"], flush=True)
        return old
    if old and (root / "Output" / old["label"]).exists():
        require(export_matches(root, root / "Output" / old["label"], old), "Output/" + old["label"] + " has edits or added files. Rename that folder, then run again.")
    used = [record["label"] for record in saved["books"].values()]
    used.extend(path.name for path in filter(Path.is_dir, (root / "Output").iterdir()))
    label = old["label"] if old else allocate_label(clean_label(source.name), used)
    if not activity.exists():
        core.init_activity(internal(root), "easy-button-library")
    backend_name = label + source.suffix.lower()
    print("Processing: " + label + " [" + source.suffix.lower().lstrip(".").upper() + "]", flush=True)
    entry = import_snapshot(root, activity, source, backend_name, fingerprint, consent)
    unchanged(source, fingerprint["stat"], "Input changed during conversion; previous output preserved. Run again for the new version.")
    stage = internal(root, ".runtime/human/staging") / uuid.uuid4().hex / "book"
    record = export_book(root, activity, entry, stage, label, source.name)
    unchanged(source, fingerprint["stat"], "Input changed while preparing readable output. Previous output and staged copy preserved; run again.")
    publish(root, saved, stage, record)
    print("Saved: Output/" + label, flush=True)
    return record


def _convert_input(root, saved, source, interactive, problems):
    try:
        record = convert_source(root, saved, source, interactive)
        if not record["historical"] and record["engine_status"] != "ready":
            problems.append(source.name + ": converted with notes; see Output/" + record["label"] + "/Conversion Notes.md.")
    except (NonReady, OSError, ValueError, KeyError) as error:
        message = source.name + ": " + str(error)
        problems.append(message)
        print("NEEDS ATTENTION: " + message, flush=True)


def process_inputs(root, *, interactive=False):
    root = Path(root)
    dirs(root)
    with run_lock(root):
        require(not internal(root, '.runtime/human/cleanup.pending.json').exists(),
                'Batch cleanup was interrupted. Run Clean Batch again before converting.')
        saved = state(root)
        recover_publication(root, saved)
        paths, problems = discover_inputs(root, saved)
        for problem in problems:
            print("NEEDS ATTENTION: " + problem, flush=True)
        if not paths:
            print("No supported documents to convert. Put " + SUPPORTED_LABEL + " files directly in Input.", flush=True)
            summary(root, saved, problems)
        for source in paths:
            _convert_input(root, saved, source, interactive, problems)
            summary(root, saved, problems)
            atomic(internal(root, ".runtime/human/checkpoint.json"), {
                "updated_at_utc": datetime.now(timezone.utc).isoformat(), "last_input": source.name,
                "books_available": len(saved["books"]), "problems": problems})
    if problems:
        print("\nOpen Output/Conversion Summary.md and review Needs attention before clearing either folder.", flush=True)
        return 10
    print("\nFinished. Open Output. Conversion Summary.md lists your documents and any notes.", flush=True)
    cleanup = 'Clean Batch.cmd' if os.name == 'nt' else './"Clean Batch.sh"'
    print(f'After saving this batch elsewhere and emptying Input and Output, use {cleanup}.', flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interactive", action="store_true")
    arguments = parser.parse_args()
    try:
        require(not (PROGRAM_ROOT / ".installing").exists(), "Update in progress; preserve files and resume the saved installation.")
        return process_inputs(ROOT, interactive=arguments.interactive)
    except (NonReady, OSError, ValueError) as error:
        print("NEEDS ATTENTION: " + str(error), flush=True)
        return 10


if __name__ == "__main__":
    raise SystemExit(main())
