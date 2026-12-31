"""Remove only a separately confirmed completed batch."""

import argparse
import json
import shutil
import sys
import time
from contextlib import ExitStack

from human_folders import LIBRARY, ROOT, core, internal, run_lock, state

from copies.store import (
    NonReady,
    atomic,
    digest_file,
    lock,
    read,
    require,
    safe,
    signature,
    stamp,
)

PENDING = ".runtime/human/cleanup.pending.json"
TARGETS = (
    LIBRARY,
    "build/human-history",
    ".runtime/human/staging",
    ".runtime/human/retired-split-cache",
    ".runtime/human/checkpoint.json",
    ".runtime/human/updates",
    ".runtime/human/state.json",
)
LOCKS = ["conversion.lock", "approval.lock", "publication.lock"]


def check(root):
    core.validate_location(root)
    for name in ("Input", "Output"):
        folder = safe(root, root / name, False)
        require(
            not folder.exists() or folder.is_dir() and not any(folder.iterdir()),
            "Empty " + name + " after saving your files.",
        )
    require(not state(root).get("pending"), "Output publication is unfinished")
    a = safe(root, internal(root, LIBRARY), False)
    if safe(root, a / "activity.json", False).exists():
        modes = core.config(a)["modes"]
        require(not modes["watch"] and not modes["schedule"], "Disable activity watch and schedule first")
    elif a.exists():
        require(internal(root, PENDING).is_file(), "Cannot verify activity configuration")
    return a


def measure(root, folder):
    entries = {}
    total = 0
    for member in sorted(folder.rglob("*")) if folder.is_dir() else [folder]:
        safe(root, member)
        if member.is_file():
            entries[str(member.relative_to(root))] = [stamp(member), digest_file(member)]
            total += member.stat().st_size
    return dict(bytes=total, files=len(entries), digest=signature(entries))


def preview(root):
    base = internal(root)
    a = check(root)
    require(not any((a / ".runtime" / n).exists() for n in LOCKS), "Active/busy conversion or publication")
    items = {}
    for name in TARGETS:
        path = safe(base, base / name, False)
        if path.exists():
            items[name] = measure(base, path)
    marker = safe(base, base / PENDING, False)
    pending = read(marker, missing=None)
    return dict(
        targets=list(items),
        files=sum(v["files"] for v in items.values()),
        bytes=sum(v["bytes"] for v in items.values()),
        items=items,
        token=signature([str(base.resolve()), items, pending]),
    )


def cleanup(root, confirmation=None, ask=None):
    require(not internal(root, ".installing").exists(), "Update in progress")
    with run_lock(root):
        base = internal(root)
        marker = safe(base, base / PENDING, False)
        plan = preview(root)
        old = read(marker, missing=None)
        if not plan["targets"] and old is None:
            print("Nothing to clean")
            return dict(files=0, bytes=0, removed_targets=[])
        if ask:
            prompt = f"Permanently remove {plan['files']} retained files ({plan['bytes']} bytes) and saved progress? Type CLEAN: "
            require(ask(prompt).strip() == "CLEAN", "Cleanup canceled")
            confirmation = plan["token"]
        require(
            plan["token"] == confirmation == preview(root)["token"],
            "Review the current batch for exact confirmation",
        )
        total = plan
        if old and all(old["items"].get(k) == v for k, v in plan["items"].items()):
            total = old
        mark(root, marker, total)
        for key in plan["targets"]:
            check(root)
            target = safe(base, base / key)
            require(measure(base, target) == plan["items"][key], "Batch changed. Review again.")
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        receipt = dict(
            removed_targets=total["targets"],
            files=total["files"],
            bytes=total["bytes"],
            completed=time.time(),
        )
        atomic(base / ".runtime/human/last-cleanup.json", receipt)
        marker.unlink()
        print("Batch cleaned")
        return receipt


def mark(root, marker, total):
    activity = check(root)
    with ExitStack() as stack:
        if (activity / ".runtime").exists():
            for name in LOCKS:
                stack.enter_context(lock(activity / ".runtime" / name, timeout=0, cleanup=True))
        atomic(marker, total)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--interactive", action="store_true")
    action.add_argument("--confirm")
    action.add_argument("--preview", action="store_true")
    flags = parser.parse_args()
    try:
        if flags.preview:
            print(json.dumps(preview(ROOT)))
        else:
            cleanup(ROOT, flags.confirm, input if flags.interactive else None)
        return 0
    except (OSError, NonReady, ValueError) as error:
        print(error)
        return 10


if __name__ == "__main__":
    sys.exit(main())
