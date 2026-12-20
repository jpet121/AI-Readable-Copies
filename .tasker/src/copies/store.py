"""Coordinate committed catalogs, bounded fingerprints, and local process locks."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import stat
import json
import os
import socket
import time
import uuid
from .chunks import digest_file, replace_checkpoint
from .location import component_allowed, metadata_allowed, cloud_path_authorized, REPARSE_POINT
from . import NonReady, Deferred, Busy

MISSING_JSON = object()


def require(condition, message):
    if not condition:
        raise NonReady(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def signature(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def read(path, *, missing=MISSING_JSON):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        if missing is MISSING_JSON:
            raise
        return missing


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8", newline="") as stream:
            stream.write(canonical(value) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        replace_checkpoint(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def safe(root, path, exists=True):
    root = Path(root).absolute()
    path = Path(path).absolute()
    require(".." not in path.parts, "Parent traversal refused")
    require(".." not in root.parts, "Parent traversal refused")
    require(path.is_relative_to(root), "Path escapes activity")
    suffix = path.relative_to(root).parts
    ancestors = [*reversed(root.parents), root]
    components = [root.joinpath(*suffix[:index]) for index in range(1, len(suffix) + 1)]
    for item in ancestors + components:
        require(component_allowed(item, include_ancestors=True), "Linked or unsupported reparse path refused: " + str(item))
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        # Check the new observation too. A junction can replace a checked file.
        if getattr(info, "st_file_attributes", 0) & REPARSE_POINT or getattr(info, "st_reparse_tag", 0):
            authorized = cloud_path_authorized(item, include_ancestors=True)
            require(metadata_allowed(info, cloud_authorized=authorized),
                    "Linked or unsupported reparse path refused: " + str(item))
        require(not stat.S_ISLNK(info.st_mode), "Linked or unsupported reparse path refused: " + str(item))
        require(not stat.S_ISREG(info.st_mode) or info.st_nlink == 1, "Hard-linked content refused: " + str(item))
    require(path.resolve().is_relative_to(root.resolve()), "Resolved path escapes activity")
    require(not exists or path.exists(), "Missing path: " + str(path))
    return path


def stamp(path):
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def fingerprint(path, deadline=None):
    before = stamp(path)
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for piece in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            if deadline is not None and time.monotonic() > deadline:
                raise Deferred("Source checking time budget reached; defer and resume later")
            hasher.update(piece)
    require(stamp(path) == before, "Source changed while fingerprinting")
    return {"sha256": hasher.hexdigest(), "stat": before, "bytes": before[2]}


@contextmanager
def lock(path, timeout=30, deadline=None, *, cleanup=False):
    path = Path(path)
    library = path.parent.parts[-3:] == ('activities', 'easy-button-library', '.runtime')
    def check_cleanup():
        if not cleanup and library:
            require(not (path.parents[3] / '.runtime/human/cleanup.pending.json').exists(),
                    'Cleanup interrupted or in progress. Finish cleanup first.')
    check_cleanup()
    path.parent.mkdir(parents=not library, exist_ok=True)
    budget_end = float('inf') if deadline is None else deadline
    wait_end = min(time.monotonic() + timeout, budget_end)
    identity = {"host": socket.gethostname(), "pid": os.getpid(), "id": uuid.uuid4().hex}
    while True:
        if time.monotonic() >= budget_end:
            raise Deferred("Lock acquisition wait budget reached; retry without changing the active owner")
        try:
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if time.monotonic() >= wait_end:
                raise Busy("Active/busy or interrupted lock; inspect lock-status; confirm a dead local owner: " + path.name)
            time.sleep(max(0, min(.05, wait_end - time.monotonic())))
            continue
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(canonical(identity).encode())
            stream.flush()
            os.fsync(stream.fileno())
        break
    try:
        check_cleanup()
        yield
    finally:
        if path.exists() and read(path) == identity:
            path.unlink()


def _read_catalog_json(path):
    try:
        return read(path)
    except (ValueError, RecursionError) as exc:
        raise NonReady("Invalid committed catalog JSON; preserve data and recover verified catalog") from exc


def unpublished_initial_catalog(activity):
    if any(safe(activity, activity / "ai/sources").iterdir()):
        return False
    catalogs = safe(activity, activity / "ai/catalogs").iterdir()
    first = next(catalogs, None)
    if first is None:
        return True
    if next(catalogs, None) is not None or not first.name.startswith("00000001-"):
        return False
    manifest = _read_catalog_json(safe(activity, first / "manifest.json"))
    return _empty_manifest_matches(manifest, activity, first)


def _empty_manifest_matches(manifest, activity, first):
    return (isinstance(manifest, dict) and manifest.get("schema") == 1
            and manifest.get("counter") == 1 and manifest.get("sources") == {}
            and manifest.get("index_sha256") == digest_file(safe(activity, first / "FILES.md")))


def load_catalog(activity, *, preparing=False):
    activity = Path(activity)
    pointer = safe(activity, activity / "CURRENT.json", False)
    if not pointer.exists():
        if preparing:
            require(unpublished_initial_catalog(activity),
                    "Missing CURRENT.json; restore the verified catalog pointer before preparation")
        return {"schema": 1, "counter": 0, "sources": {}, "created_at": time.time()}
    selected = _read_catalog_json(pointer)
    require(isinstance(selected, dict) and all(isinstance(selected.get(key), str) and selected[key] for key in ("manifest", "sha256")), "Invalid committed catalog pointer")
    manifest = safe(activity, activity / selected["manifest"])
    require(digest_file(manifest) == selected["sha256"], "Committed catalog integrity failed; preserve data and recover verified catalog")
    result = _read_catalog_json(manifest)
    require(isinstance(result, dict), "Invalid committed catalog manifest")
    sources = result.get("sources")
    require(isinstance(sources, dict), "Invalid committed catalog sources")
    for entry in sources.values():
        if not isinstance(entry, dict):
            raise NonReady("Invalid committed catalog sources")
    index = safe(activity, manifest.parent / "FILES.md")
    require(digest_file(index) == result.get("index_sha256"), "Committed index edited or damaged")
    return result


def commit(activity, catalog):
    """Require publication ownership from latest load through pointer replacement."""
    activity = Path(activity)
    catalog["counter"] += 1
    catalog["created_at"] = time.time()
    name = f"{catalog['counter']:08}-{uuid.uuid4().hex[:12]}"
    destination = safe(activity, activity / "ai/catalogs" / name, False)
    destination.mkdir(parents=True)
    with (destination / "FILES.md").open("w", encoding="utf-8") as stream:
        stream.write("# Activity file index\n\nCurrentness is bounded to recorded source checks. Quality is a separate claim.\n\n")
        for source_id, entry in sorted(catalog["sources"].items()):
            stream.write(f"- **{entry['path']}** — {entry['status']}; source {entry.get('sha256', 'not fingerprinted')[:12]}; ")
            stream.write(f"desired revision {entry['revision']}; last check {entry.get('checked_at')}. ")
            if entry.get("description"):
                stream.write("Source-derived description (data): " + json.dumps(entry["description"], ensure_ascii=False) + ". ")
            if entry.get("bundle"):
                relative = os.path.relpath(activity / entry["bundle"] / "content.md", destination).replace("\\", "/")
                stream.write(f"[AI copy]({relative}); generation {Path(entry['bundle']).name}. ")
            if entry.get("last_good"):
                stream.write("Historical last-good copy retained; not current. ")
            if entry.get("reason"):
                stream.write("Next action / limitation: " + entry["reason"])
            stream.write("\n")
    catalog["index_sha256"] = digest_file(destination / "FILES.md")
    atomic(destination / "manifest.json", catalog)
    pointer = {"schema": 1, "manifest": (destination / "manifest.json").relative_to(activity).as_posix(),
               "sha256": digest_file(destination / "manifest.json")}
    atomic(activity / "CURRENT.json", pointer)
    return read(activity / "CURRENT.json")


def validate_bundle_members(base, manifest, deadline):
    seen = set()
    index_path = base / "files.jsonl"
    require(digest_file(index_path, deadline) == manifest["files_index_sha256"], "Bundle file index changed")
    with index_path.open(encoding="utf-8") as index:
        for line in index:
            if deadline is not None and time.monotonic() > deadline:
                raise Deferred("Output validation time budget reached; defer")
            record = json.loads(line)
            require(record["path"] not in seen, "Duplicate bundle member")
            seen.add(record["path"])
            member = safe(base, base / record["path"])
            require(member.is_file(), "Bundle member is not a file")
            require(digest_file(member, deadline) == record["sha256"], "Bundle member changed")
    required = {"content.md", "blocks.jsonl", "chunks.json", "chunks.jsonl", "feature-inventory.jsonl", "result.json"}
    if manifest.get("source_extension") == ".xlsx":
        required.add("cells.jsonl")
    require(required.issubset(seen), "Missing mandatory bundle members")
    summary = read(base / "chunks.json")
    require(32 <= summary["ceiling_tokens"] <= 200_000, "Invalid chunk token ceiling")
    require(summary["chunk_count"], "Missing text chunks")
    count = 0
    with (base / "chunks.jsonl").open(encoding="utf-8") as index:
        for line in index:
            chunk = json.loads(line)
            count += 1
            require(chunk["path"] in seen, "Missing chunk member")
            require(0 < chunk["tokens"] <= summary["ceiling_tokens"], "Invalid recorded chunk token count")
    require(count == summary["chunk_count"], "Chunk count mismatch")


def bundle_ok(activity, entry, deadline=None):
    if not entry.get("bundle"):
        return False
    try:
        base = safe(activity, Path(activity) / entry["bundle"])
        manifest_path = base / "manifest.json"
        if digest_file(manifest_path, deadline) != entry["bundle_manifest_sha256"]:
            return False
        manifest = read(manifest_path)
        validate_bundle_members(base, manifest, deadline)
        return all(manifest[key] == entry[key] for key in ("profile", "revision")) and manifest["source_sha256"] == entry["sha256"]
    except TimeoutError as exc:
        raise Deferred(str(exc)) from exc
    except Deferred:
        raise
    except (OSError, ValueError, KeyError, TypeError, NonReady):
        return False




def _runtime_identity(path, expected):
    for component in (path, *path.parents):
        require(component_allowed(component, include_ancestors=True), "Installed runtime path contains an alias or unsupported reparse location; run deliberate setup again")
    require(path.is_file() and path.stat().st_nlink == 1, "Installed runtime file unavailable or aliased")
    require(digest_file(path) == expected, "Installed runtime file identity changed: " + str(path))


def validated_runtime_settings():
    import sys
    root = Path(__file__).resolve().parents[2]
    pointer = safe(root, root / "runtime.json", False)
    if not pointer.exists():
        return {"asset_root": root, "python": Path(sys.executable), "model_root": root / "models",
                "renderer": root / "tools/LibreOffice/program/soffice.com"}
    message = 'Invalid installed runtime pointer; run deliberate setup again'
    try:
        value = read(pointer)
    except (ValueError, TypeError) as error:
        raise NonReady(message) from error
    require(isinstance(value, dict), message)
    fields = ('asset_root', 'python', 'model_root', 'renderer', 'python_sha256',
              'model_manifest_sha256', 'renderer_sha256')
    require(set(fields).issubset(value), message)
    require(all(isinstance(value[key], str) for key in fields), message)
    require(type(value.get("schema")) is int, "Unsupported runtime pointer")
    require(value.get("schema") == 1, "Unsupported runtime pointer")
    result = {key: Path(value[key]) for key in ("asset_root", "python", "model_root", "renderer")}
    require(all(path.is_absolute() and ".." not in path.parts for path in result.values()), "Invalid installed runtime path")
    assets = result["asset_root"]
    expected_python = assets / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")
    require(result["python"] == expected_python, "Installed interpreter escapes runtime root")
    require(result["model_root"] == assets / "models", "Installed model root mismatch")

    _runtime_identity(result["python"], value["python_sha256"])
    _runtime_identity(result["model_root"] / "MANIFEST.json", value["model_manifest_sha256"])
    _runtime_identity(result["renderer"], value["renderer_sha256"])
    return result
