"""Manage local conversion activities."""

import argparse
import datetime
import json
import socket
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent / "src"))
from copies import core as c
from copies.core import init_activity
from copies.store import atomic, lock, read, require, safe, signature

ROOT = Path(__file__).resolve().parent


def execute(args):
    cmd = args.action
    if cmd == "init":
        return init_activity(ROOT, args.name, args.approval_threshold), 0
    if cmd in ("_worker", "_pdf_batch"):
        import socket

        from copies.convert import run

        def offline(*args, **kw):
            raise RuntimeError("Offline conversion")

        socket.socket.connect = socket.getaddrinfo = socket.create_connection = offline
        if cmd == "_pdf_batch":
            from copies.pdf_batch import serve

            return serve(), 0
        return run(args.request), 0
    a = safe(ROOT / "activities", ROOT / "activities" / args.activity)
    if cmd == "prepare":
        return c.prepare(a, args.scope, args.origin)
    if cmd == "approve":
        return c.approve(a, args.confirm), 0
    if cmd == "status":
        return c.load_catalog(a), 0
    if cmd == "resolve-conflict":
        return c.resolve_conflict(a, args.source, args.confirm), 0
    if cmd in ("schedule", "watch"):
        return trigger(a, cmd, args.once)
    if cmd == "modes":
        with lock(a / ".runtime/publication.lock"):
            value = c.config(a)
            value["modes"][args.mode] = args.enabled == "yes"
            atomic(a / "activity.json", value)
            return c.config(a), 0
    return recover(a, args)


def recover(a, args):
    import psutil

    path = safe(a, a / ".runtime" / args.lock)
    record = read(path)
    if args.action == "lock-status":
        return record, 0
    require(
        record["host"] == socket.gethostname() and not psutil.pid_exists(record["pid"]),
        "Protect active or foreign locks",
    )
    token = signature([str(path), record])
    if not args.confirm:
        return dict(confirmation_required=True, confirmation_token=token), 0
    require(args.confirm == token and read(path) == record, "Lock changed")
    path.rename(path.with_name("recovered-" + token))
    return dict(recovered=True), 0


def trigger(a, mode, once):
    startup = True
    while True:
        cfg = c.config(a)
        if not cfg["modes"][mode]:
            return dict(status="disabled", ready=False), 10
        now = datetime.datetime.now(ZoneInfo(cfg["timezone"]))
        marker = a / ".runtime/schedule.json"
        date = now.date().isoformat()
        due = now.strftime("%H:%M") >= cfg["schedule_time"] and read(marker, missing=None) != date
        if startup or mode == "watch" or due:
            answer = c.prepare(a, None, mode)
            if mode == "schedule" and due:
                atomic(marker, date)
            if once:
                return answer
            print(json.dumps(answer[0]), flush=True)
        startup = False
        time.sleep(cfg["watch_interval_seconds"])


def main():
    require(
        not (ROOT / ".installing").exists(),
        "Update in progress; preserve files and resume the saved installation.",
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices="init prepare approve status resolve-conflict schedule watch modes lock-status recover-lock _worker _pdf_batch".split(),
    )
    for option in ("activity", "confirm", "source", "request", "name"):
        parser.add_argument("--" + option)
    parser.add_argument("--approval-threshold", type=int)
    parser.add_argument("--scope", nargs="+")
    parser.add_argument(
        "--origin", default="before-task", choices=["manual", "before-task", "watch", "schedule"]
    )
    parser.add_argument("--mode", choices=["before-task", "watch", "schedule"])
    parser.add_argument("--enabled", choices=["yes", "no"])
    parser.add_argument("--lock", choices=["conversion.lock", "publication.lock", "approval.lock"])
    parser.add_argument("--once", action="store_true")
    try:
        value, status = execute(parser.parse_args())
        print(json.dumps(value))
        return status
    except Exception as error:
        print(json.dumps(dict(ready=False, error=str(error))))
        return 20


if __name__ == "__main__":
    sys.exit(main())
