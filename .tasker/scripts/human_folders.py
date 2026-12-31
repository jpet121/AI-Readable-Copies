"""Convert stable inputs and publish a recoverable export per document."""

import os
import shutil
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple
from itertools import batched
from urllib.parse import quote

PROGRAM_ROOT = Path(__file__).resolve().parents[1]
ROOT = PROGRAM_ROOT.parent
sys.path.insert(0, str(PROGRAM_ROOT / "src"))
from human_export import allocate_label, clean_label, export_book, export_matches

from copies import core
from copies.store import (
    NonReady,
    atomic,
    digest_file,
    load_catalog,
    read,
    require,
    safe,
    stamp,
)

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".pptx"}
MAX_PREPARE_PASSES = 12
prepare_visible = core.prepare
LIBRARY = "activities/easy-button-library"


def internal(root, relative=""):
    sub = Path(root) / ".tasker"
    return (sub if (sub / "scripts/human_folders.py").is_file() else Path(root)) / relative


def dirs(root):
    core.validate_location(root)
    for path in (
        root / "Input",
        root / "Output",
        internal(root, ".runtime/human/staging"),
        internal(root, "build/human-history"),
    ):
        safe(root, path, False).mkdir(parents=True, exist_ok=True)


class Ledger(dict):
    """Only the batch writer uses incremental saves. Other callers save snapshots."""
    incremental = False
    sequence = 0


def updates(root):
    return safe(root, internal(root, ".runtime/human/updates"), False)


def entries(root):
    folder = updates(root)
    if folder.exists():
        for path in sorted(folder.iterdir()):
            if len(path.stem) == 20 and path.stem.isdecimal() and path.suffix == ".json":
                yield int(path.stem), path


def state(root):
    result = Ledger(read(
        safe(root, internal(root, ".runtime/human/state.json"), False),
        missing=dict(schema=1, consents={}, books={}, pending=None),
    ))
    result.sequence = result.get("compacted", 0)
    for number, path in entries(root):
        if number <= result.get("compacted", 0):
            continue
        require(number == result.sequence + 1, "Missing batch update")
        change = read(safe(root, path))
        result["pending"] = change["pending"]
        result["books"].update(change.get("books", {}))
        result["consents"].update(change.get("consents", {}))
        if "revoked" in change:
            event = change["revoked"]
            result["consents"].pop(event["source"])
            result.setdefault("consent_history", []).append(event)
        result.sequence = number
    return result


def save(root, value):
    # Commit the watermark before pruning. Interrupted pruning is safe to repeat.
    if isinstance(value, Ledger) and value.sequence:
        value["compacted"] = value.sequence
    atomic(safe(root, internal(root, ".runtime/human/state.json"), False), value)
    for number, path in entries(root):
        if number <= value.get("compacted", 0):
            safe(root, path).unlink()


def persist(root, saved, **fields):
    if not getattr(saved, "incremental", False):
        save(root, saved)
        return
    number = saved.sequence + 1
    path = safe(root, updates(root) / f"{number:020}.json", False)
    require(not path.exists(), "Reload batch state before continuing")
    atomic(path, dict(pending=saved["pending"], **fields))
    saved.sequence = number


@contextmanager
def run_lock(root):
    file = safe(root, internal(root, ".runtime/human/run.lock"), False)
    file.parent.mkdir(exist_ok=True, parents=True)
    with file.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise NonReady("Conversion is already running") from exc
        yield


def size_consent(path, threshold, previous=None, ask=None):
    now = stamp(path)
    if now[2] <= threshold:
        return dict(stat=now, required=False)
    if previous and previous.get("stat") == now and previous.get("approved") is True:
        return previous
    require(
        ask is not None,
        f"{path.name} exceeds the permission threshold of {threshold:,} bytes. Run Convert interactively.",
    )
    prompt = f"{path.name} ({now[2]:,} bytes, version {now}) exceeds {threshold:,} bytes. Allow up to 12 local 600-second passes? Storage and memory limits apply. Type YES: "
    require(ask(prompt).strip() == "YES", "Permission declined")
    require(stamp(path) == now, "File changed during approval")
    return dict(required=True, approved=True, stat=now, time=time.time())


def revoke(root, saved, name):
    previous = saved["consents"].pop(name)
    saved.setdefault("consent_history", []).append(
        dict(source=name, approval=previous, reason="Changed or unavailable", time=time.time())
    )
    persist(root, saved, revoked=saved["consent_history"][-1])


def reconcile(root, saved):
    for name, record in list(saved["consents"].items()):
        try:
            path = safe(root / "Input", root / "Input" / name)
            if path.is_file() and stamp(path) == record["stat"]:
                continue
        except (OSError, NonReady):
            pass
        revoke(root, saved, name)


def discover_inputs(root, saved):
    reconcile(root, saved)
    paths, errors = [], []
    for item in sorted((root / "Input").iterdir(), key=lambda p: p.name.casefold()):
        if item.name.startswith("~$"):
            continue
        if item.is_dir():
            errors.append(item.name + ": subfolder not processed")
        elif item.suffix.lower() not in SUPPORTED_EXTENSIONS:
            errors.append(item.name + ": unsupported format")
        else:
            paths.append(item)
    return paths, errors


def publish(root, saved, stage, record):
    base = internal(root)
    archive = Path("build/human-history") / record["label"] / uuid.uuid4().hex
    require(not saved["pending"], "Recover pending publication first")
    saved["pending"] = dict(
        stage=stage.relative_to(base).as_posix(), record=record, archive=archive.as_posix()
    )
    persist(root, saved)
    recover_publication(root, saved)


def recover_publication(root, saved):
    pending = saved["pending"]
    if not pending:
        return
    new = pending["record"]
    name = new["input_name"]
    target = safe(root / "Output", root / "Output" / new["label"], False)
    stage = safe(internal(root, ".runtime/human/staging"), internal(root, pending["stage"]), False)
    archive = safe(internal(root, "build/human-history"), internal(root, pending["archive"]), False)
    if stage.exists():
        require(export_matches(root, stage, new), "Review the edited staging folder")
        if target.exists():
            old = saved["books"].get(name)
            require(
                old and export_matches(root, target, old),
                "Output contains edits or added files. Rename it before retrying.",
            )
            archive.parent.mkdir(parents=True, exist_ok=True)
            require(not archive.exists(), "Review earlier archive")
            target.rename(archive)
        stage.rename(target)
    require(
        export_matches(root, target, new), "Publication interrupted. Keep the staged and published folders."
    )
    saved["books"][name] = new
    saved["pending"] = None
    try:
        persist(root, saved, books={name: new})
    except Exception:
        saved["pending"] = pending
        raise


def summary(root, saved, problems=None):
    reconcile(root, saved)
    target = safe(root, root / "Output/Conversion Summary.md", False)
    content = ["# Your converted documents", "", "| Document | Text | Status |", "|---|---|---|"]
    for name, record in saved["books"].items():
        label = record["label"]
        status = "Converted" if record["engine_status"] == "ready" else "Converted with notes"
        if record["historical"]:
            status = "Historical"
        if not (root / "Input" / name).is_file():
            status = "Input removed"
        elif any(e.startswith(name + ":") and "converted with notes" not in e for e in problems or []):
            status = "Previous output retained"
        links = " ".join("[Read](" + quote(label + "/" + p["path"]) + ")" for p in record["parts"])
        content.append(f"| {label} | {links} | {status} |")
    if problems:
        content += ["", "## Needs attention", *problems]
    revision = digest_file(target) if target.exists() else None
    if revision and revision != saved.get("summary_sha256"):
        backup = safe(
            root, internal(root, "build/human-history/Summaries") / (uuid.uuid4().hex + ".md"), False
        )
        backup.parent.mkdir(exist_ok=True)
        shutil.copyfile(target, backup)
        require(digest_file(backup) == revision, "Summary changed while saving")
        saved.setdefault("summary_history", []).append(backup.relative_to(internal(root)).as_posix())
    if saved.get("summary_history"):
        content += ["", "## Saved summary edits", *["- " + v for v in saved["summary_history"]]]
    draft = internal(root, ".runtime/human") / (uuid.uuid4().hex + ".md")
    draft.write_text("\n".join(content) + "\n", encoding="utf8")
    require((digest_file(target) if target.exists() else None) == revision, "Summary changed")
    draft.replace(target)
    saved["summary_sha256"] = digest_file(target)
    save(root, saved)


def units(activity, name):
    total = 0
    for progress in (activity / ".runtime/staging").glob("*/extraction-progress.json"):
        request = read(safe(activity, progress.with_name("request.json"), False), missing={})
        if request.get("source_name") == name:
            total += read(safe(activity, progress)).get("units", 0)
    return total


def import_snapshot(activity, source, name, fp):
    dest = safe(activity, activity / "originals" / name, False)
    if dest.exists() and digest_file(dest) == fp["sha256"]:
        return dest
    require(shutil.disk_usage(activity).free >= fp["bytes"] + 128 * 1024**2, "Not enough disk space")
    tmp = safe(activity, activity / ".runtime" / uuid.uuid4().hex, False)
    shutil.copyfile(source, tmp)
    require(digest_file(tmp) == fp["sha256"] and stamp(source) == fp["stat"], "Source changed during import")
    if dest.exists():
        history = safe(
            activity, activity / ".runtime/input-history" / name / (uuid.uuid4().hex + dest.suffix), False
        )
        history.parent.mkdir(exist_ok=True, parents=True)
        dest.rename(history)
    tmp.rename(dest)
    return dest


def authorize(activity, event, fp, consent, source, dest, version):
    require(
        consent.get("approved") and stamp(source) == fp["stat"] and stamp(dest) == version, "Approval changed"
    )
    require(event["source"] == dest.name and event["bytes"] == fp["bytes"], "Approval scope mismatch")
    grant = core.approve(activity, event["confirmation_token"])
    if grant["source_sha256"] != fp["sha256"]:
        core.revoke_if_changed(activity, dest.name)
        raise NonReady("Imported source changed")


class Job(NamedTuple):
    activity: Path
    source: Path
    dest: Path
    fp: dict
    consent: dict
    label: str
    version: list
    progress: int


def prepare_copy(job, first):
    a, source, dest, fp, consent, label, version, progress = job
    require(stamp(dest) == version, "Snapshot changed while queued")
    stalls = 0
    for n in range(MAX_PREPARE_PASSES):
        before = progress if n == 0 else units(a, dest.name)
        result, status = (
            first.result() if first is not None and n == 0 else prepare_visible(a, dest.name, "manual")
        )
        approval = next((e for e in result.get("events", []) if e.get("approval_required")), None)
        if approval:
            authorize(a, approval, fp, consent, source, dest, version)
            continue
        entry = next((r for r in load_catalog(a)["sources"].values() if r["path"] == dest.name), {})
        if accepted(result, status, entry):
            require(
                stamp(dest) == version and digest_file(dest) == fp["sha256"] == entry["sha256"],
                "Snapshot changed",
            )
            require(entry["profile"] == core.profile(core.config(a)), "Settings changed")
            return entry
        stalls = stalls + 1 if units(a, dest.name) <= before else 0
        require(
            stalls < 2 and entry.get("status") not in ("failed", "conflict"), "Inspect activity and retry"
        )
    raise NonReady("Pass limit reached. Retry from the checkpoint.")


def accepted(result, status, entry):
    if not entry.get("bundle"):
        return False
    if entry.get("status") == "ready":
        return status == 0 and result.get("ready") is True
    catalog = result.get("catalog", {})
    return (
        status == 10
        and result.get("status") == "non-ready"
        and entry.get("status") == "partial"
        and catalog.get("manifest")
        and catalog.get("index")
        and any(
            row.get("entry") == entry and row.get("source") == entry["path"]
            for row in result.get("sources", [])
        )
    )


def plan_source(root, saved, source, interactive, reserved):
    safe(root / "Input", source)
    a = safe(root, internal(root, LIBRARY), False)
    settings = core.config(a) if a.exists() else core.DEFAULT
    threshold = min(50_000_000_000, settings["approval_threshold_bytes"])
    require(source.is_file(), "Input must be an ordinary file")
    consent = size_consent(
        source, threshold, saved["consents"].get(source.name), input if interactive else None
    )
    saved["consents"][source.name] = consent
    persist(root, saved, consents={source.name: consent})
    fp = core.fingerprint(source, time.monotonic() + 600)
    if consent.get("sha256", fp["sha256"]) != fp["sha256"] or fp["stat"] != consent["stat"]:
        revoke(root, saved, source.name)
        raise NonReady("Version changed. Approve again.")
    consent["sha256"] = fp["sha256"]
    persist(root, saved, consents={source.name: consent})
    old = saved["books"].get(source.name)
    if old and old["label"].casefold() == "conversion summary.md":
        old = None
    if old and (root / "Output" / old["label"]).exists():
        require(
            export_matches(root, root / "Output" / old["label"], old), "Keep your edits and rename the output"
        )
        if (
            old["source_sha256"] == fp["sha256"]
            and not old["historical"]
            and old["engine_profile"] == core.profile(settings)
        ):
            return old
    label = old["label"] if old else allocate_label(clean_label(source.name), occupied=reserved)
    if not a.exists():
        core.init_activity(internal(root), a.name)
    dest = import_snapshot(a, source, label + source.suffix.lower(), fp)
    reserved.add(label.casefold())
    return Job(a, source, dest, fp, consent, label, stamp(dest), units(a, dest.name))


def complete(root, saved, job, results):
    if isinstance(job, dict):
        return job
    a, source, fp, label = job.activity, job.source, job.fp, job.label
    entry = prepare_copy(job, results.get(job.dest.name))
    stage = internal(root, ".runtime/human/staging") / uuid.uuid4().hex / "book"
    require(stamp(source) == fp["stat"], "Source changed during processing")
    record = export_book(root, a, entry, stage, label, source.name)
    require(
        stamp(source) == fp["stat"] and digest_file(source) == fp["sha256"], "Input changed during export"
    )
    publish(root, saved, stage, record)
    return record


def process_inputs(root, *, interactive=False):
    dirs(root)
    with run_lock(root):
        require(
            not internal(root, ".runtime/human/cleanup.pending.json").exists(), "Finish interrupted cleanup"
        )
        saved = state(root)
        recover_publication(root, saved)
        for item in (root / "Output").iterdir():
            if item.name.casefold() == "conversion summary.md" and item.is_dir():
                raise NonReady(f"Move the conflicting folder {item} to a safe location and retry")
        saved.incremental = True
        paths, errors = discover_inputs(root, saved)
        try:
            run_groups(root, saved, paths, errors, interactive)
        except (OSError, NonReady, ValueError, KeyError, KeyboardInterrupt):
            # Reload only committed changes, including any interrupted publication.
            summary(root, state(root), errors + ["Batch interrupted. Retry to resume."])
            raise
        summary(root, saved, errors)
    for error in errors:
        print(error, flush=True)
    print("Open Output/Conversion Summary.md")
    return 10 if errors else 0


def run_groups(root, saved, paths, errors, interactive):
    reserved = {row["label"].casefold() for row in saved["books"].values()}
    reserved.update(p.name.casefold() for p in (root / "Output").iterdir())
    with core.pdf_batch.scope(paths):
        for group in batched(paths, 12):
            jobs = {}
            for source in group:
                print("Checking " + source.name, flush=True)
                try:
                    jobs[source] = plan_source(root, saved, source, interactive, reserved)
                except (OSError, NonReady, ValueError, KeyError) as exc:
                    errors.append(source.name + ": " + str(exc))
            small = [
                job.dest.name
                for job in jobs.values()
                if isinstance(job, Job)
                and not job.consent.get("required")
                and job.fp["bytes"] <= 32 * 2**20
            ]
            results = core.batch_first_pass(internal(root, LIBRARY), small)
            for source, job in jobs.items():
                try:
                    record = complete(root, saved, job, results)
                    if record["engine_status"] != "ready":
                        errors.append(source.name + ": converted with notes")
                except (OSError, NonReady, ValueError, KeyError) as exc:
                    errors.append(source.name + ": " + str(exc))
                    if saved["pending"]:
                        raise
                atomic(
                    internal(root, ".runtime/human/checkpoint.json"),
                    dict(last_input=source.name, problems=errors),
                )


def main():
    try:
        require(
            not (PROGRAM_ROOT / ".installing").exists(),
            "Update in progress; preserve files and resume the saved installation.",
        )
        return process_inputs(ROOT, interactive="--interactive" in sys.argv)
    except (NonReady, OSError, ValueError) as exc:
        print(exc)
        return 10


if __name__ == "__main__":
    sys.exit(main())
