"""Checks for local reads and durable publication."""

import hashlib
import json
import os
import socket
import stat
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import Busy, Deferred, NonReady
from .chunks import digest_file, replace_checkpoint
from .location import cloud_path_authorized, component_allowed, metadata_allowed


def require(value, message):
    if not value:
        raise NonReady(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def signature(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def read(path, *, missing=...):
    try:
        return json.loads(Path(path).read_bytes())
    except FileNotFoundError:
        if missing is ...:
            raise
        return missing


def atomic(path, value):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    work = path.with_name(uuid.uuid4().hex + ".tmp")
    with work.open("xb") as stream:
        stream.write(canonical(value).encode())
        stream.flush()
        os.fsync(stream.fileno())
    try:
        replace_checkpoint(work, path)
    finally:
        work.unlink(missing_ok=True)


def safe(root, path, exists=True):
    root, path = Path(root).absolute(), Path(path).absolute()
    require(".." not in path.parts and path.is_relative_to(root), "Path escapes workspace")
    for node in (*reversed(path.parents), path):
        reason = "Linked or unsupported path: " + str(node)
        require(component_allowed(node, include_ancestors=True), reason)
        try:
            info = node.lstat()
        except FileNotFoundError:
            continue
        require(not stat.S_ISLNK(info.st_mode) and not node.is_junction(), reason)
        # A reparse point may have replaced a previously checked path component.
        if not metadata_allowed(info, cloud_authorized=False):
            approved = cloud_path_authorized(node, include_ancestors=True)
            require(metadata_allowed(info, cloud_authorized=approved), reason)
        require(not stat.S_ISREG(info.st_mode) or info.st_nlink == 1, "Hard-linked file")
    require(path.resolve().is_relative_to(root.resolve()), "Resolved path outside workspace")
    require(not exists or path.exists(), "Missing path: " + str(path))
    return path


def stamp(path):
    s = Path(path).stat()
    return [s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns]


def fingerprint(path, deadline=None):
    version = stamp(path)
    try:
        sha = digest_file(path, deadline)
    except TimeoutError as error:
        raise Deferred("Retry source checking") from error
    require(version == stamp(path), "File changed during verification")
    return dict(stat=version, bytes=version[2], sha256=sha)


def _runtime_identity(path, sha):
    require(
        all(component_allowed(x, include_ancestors=True) for x in (*path.parents, path)),
        "Installed file has an alias or unsupported reparse point",
    )
    require(path.is_file() and path.stat().st_nlink == 1, "Installed file unavailable or aliased")
    require(digest_file(path) == sha, "Installed file identity changed")


def validated_runtime_settings():
    base = Path(__file__).resolve().parents[2]
    pointer = safe(base, base / "runtime.json", False)
    if not pointer.exists():
        return dict(
            asset_root=base,
            model_root=base / "models",
            python=Path(sys.executable),
            renderer=base / "tools/LibreOffice/program/soffice.com",
        )
    try:
        config = read(pointer)
        paths = {key: Path(config[key]) for key in ("python", "renderer", "asset_root", "model_root")}
        hashes = [config[key + "_sha256"] for key in ("python", "renderer", "model_manifest")]
        if type(config["schema"]) != int or config["schema"] != 1 or not all(type(h) == str for h in hashes):
            raise ValueError
    except (ValueError, TypeError, KeyError) as exc:
        raise NonReady("Invalid settings, run deliberate setup again") from exc
    require(
        all(p.is_absolute() and ".." not in p.parts for p in paths.values()), "Invalid installed runtime path"
    )
    base = paths["asset_root"]
    exe = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    require(
        paths["python"] == base / ".venv" / exe and paths["model_root"] == base / "models",
        "Wrong software root",
    )
    for item, sha in zip((paths["python"], paths["renderer"], base / "models/MANIFEST.json"), hashes):
        _runtime_identity(item, sha)
    return paths


def clean_guard(path, cleanup):
    if not cleanup and path.parent.parts[-3:] == ("activities", "easy-button-library", ".runtime"):
        require(
            not (path.parents[3] / ".runtime/human/cleanup.pending.json").exists(),
            "Finish interrupted cleanup first",
        )


@contextmanager
def lock(path, timeout=30, deadline=None, *, cleanup=False):
    path = Path(path)
    safe(path.parent, path, False)
    clean_guard(path, cleanup)
    path.parent.mkdir(exist_ok=True)
    stop = time.monotonic() + timeout
    owner = dict(pid=os.getpid(), host=socket.gethostname(), id=uuid.uuid4().hex)
    while True:
        now = time.monotonic()
        if deadline is not None and now >= deadline:
            raise Deferred("Lock deadline reached")
        try:
            handle = path.open("xb")
            break
        except FileExistsError:
            if now >= stop:
                raise Busy(f"Check lock-status for {path.name}")
            time.sleep(min(0.04, stop - now))
    with handle:
        handle.write(canonical(owner).encode())
        handle.flush()
        os.fsync(handle.fileno())
    try:
        clean_guard(path, cleanup)
        yield
    finally:
        if read(path, missing=None) == owner:
            path.unlink()


def index_text(rows):
    yield "# Activity file index\n\nCheck freshness before using a copy.\n"
    for item in rows:
        yield f"- {item['path']} ({item['status']}) revision {item['revision']} at {item.get('checked_at')}"
        yield f"  {item.get('sha256', 'unverified')} {item.get('description', '')} {item.get('profile', '')}"
        yield "  " + item.get("reason", "")
        from urllib.parse import quote

        yield "  [Original](../../../originals/" + quote(item["path"]) + ")"
        if item.get("bundle") and item.get("status") in ("partial", "ready"):
            yield f"  [Read](../../../{item['bundle']}/content.md)"


def commit(activity, catalog):
    catalog.update(counter=catalog["counter"] + 1, created_at=time.time())
    folder = safe(activity, activity / "ai/catalogs" / uuid.uuid4().hex, False)
    folder.mkdir()
    index = folder / "FILES.md"
    index.write_text("\n".join(index_text(catalog["sources"].values())), encoding="utf8")
    catalog["index_sha256"] = digest_file(index)
    file = folder / "manifest.json"
    atomic(file, catalog)
    ref = dict(schema=1, manifest=file.relative_to(activity).as_posix(), sha256=digest_file(file))
    atomic(activity / "CURRENT.json", ref)
    return ref


def load_catalog(activity, *, preparing=False):
    current = safe(activity, activity / "CURRENT.json", False)
    if current.exists():
        ref = read(current)
        file = safe(activity, activity / ref["manifest"])
        require(digest_file(file) == ref["sha256"], "Catalog integrity check failed")
    else:
        folders = list(safe(activity, activity / "ai/catalogs").iterdir())
        require(preparing and len(folders) == 1, "Missing current catalog pointer")
        file = safe(activity, folders[0] / "manifest.json")
    data = read(file)
    require(
        type(data.get("sources")) == dict and all(type(x) == dict for x in data["sources"].values()),
        "Invalid catalog entries",
    )
    require(
        digest_file(safe(activity, file.parent / "FILES.md")) == data["index_sha256"], "Catalog index edited"
    )
    if not current.exists():
        require(
            data["counter"] == 1 and not data["sources"] and not any((activity / "ai/sources").iterdir()),
            "Cannot recover populated catalog",
        )
        atomic(
            current, dict(schema=1, manifest=file.relative_to(activity).as_posix(), sha256=digest_file(file))
        )
    return data


def validate_bundle_members(folder, manifest, deadline):
    index = safe(folder, folder / "files.jsonl")
    require(digest_file(index, deadline) == manifest["files_index_sha256"], "File inventory changed")
    members = set()
    with index.open(encoding="utf8") as stream:
        for row in stream:
            data = json.loads(row)
            name = data["path"]
            require(name not in members, "Duplicate file")
            require(digest_file(safe(folder, folder / name), deadline) == data["sha256"], "File changed")
            members.add(name)
    required = {
        "content.md",
        "blocks.jsonl",
        "chunks.json",
        "chunks.jsonl",
        "feature-inventory.jsonl",
        "result.json",
    }
    if manifest["source_extension"] == ".xlsx":
        required.add("cells.jsonl")
    require(required <= members, "Missing required content")
    summary = read(folder / "chunks.json")
    require(32 <= summary["ceiling_tokens"] <= 200000, "Invalid part budget")
    count = 0
    with (folder / "chunks.jsonl").open(encoding="utf8") as stream:
        for count, row in enumerate(stream, 1):
            part = json.loads(row)
            require(
                part["path"] in members and 0 < part["tokens"] <= summary["ceiling_tokens"], "Invalid part"
            )
    require(count and count == summary["chunk_count"], "Missing part")


def bundle_ok(a, item, deadline=None):
    try:
        folder = safe(a, a / item["bundle"])
        manifest = safe(folder, folder / "manifest.json")
        require(digest_file(manifest, deadline) == item["bundle_manifest_sha256"], "Manifest changed")
        record = read(manifest)
        validate_bundle_members(folder, record, deadline)
        require(read(folder / "result.json") == record["result"], "Conversion status mismatch")
        return (record["profile"], record["source_sha256"], record["revision"]) == identity(item)
    except TimeoutError as exc:
        raise Deferred("Validation timed out") from exc
    except (KeyError, TypeError, ValueError, OSError, NonReady):
        return False


def identity(row):
    return row["profile"], row["sha256"], row["revision"]
