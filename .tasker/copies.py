"""Local file preparation CLI. Run --help for the supported interface."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import argparse
import socket
import json
import sys
import time

sys.dont_write_bytecode = True
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from copies.store import NonReady, read, atomic, safe, lock, load_catalog, require, signature, digest_file
from copies.core import init_activity, prepare, approve, config, resolve_conflict


COMMAND_ARGUMENTS = {
    "init": [("--name", {"required": True}), ("--approval-threshold", {"type": int})],
    "prepare": [("--scope", {"nargs": "+"}), ("--origin", {"choices": ["manual", "before-task", "watch", "schedule"], "default": "before-task"})],
    "status": [],
    "approve": [("--confirm", {"required": True})],
    "resolve-conflict": [("--source", {"required": True}), ("--confirm", {})],
    "modes": [("--mode", {"choices": ["before-task", "watch", "schedule"], "required": True}), ("--enabled", {"choices": ["yes", "no"], "required": True})],
    "watch": [("--once", {"action": "store_true"})],
    "schedule": [("--once", {"action": "store_true"})],
    "lock-status": [("--lock", {"choices": ["publication.lock", "conversion.lock", "approval.lock"], "required": True})],
    "recover-lock": [("--lock", {"choices": ["publication.lock", "conversion.lock", "approval.lock"], "required": True}), ("--confirm", {})],
    "_worker": [("--request", {"required": True})],
}


def foreground(activity, origin, once):
    first = True
    while True:
        settings = config(activity)
        now = datetime.now(ZoneInfo(settings["timezone"]))
        marker = activity / ".runtime/schedule-last-date.json"
        due = any((origin == "watch", first)) or (
            now.strftime("%H:%M") >= settings["schedule_time"]
            and read(marker, missing={}).get("date") != now.date().isoformat())
        if due:
            result, code = prepare(activity, origin=origin)
            if not once:
                print(json.dumps(result, ensure_ascii=False), flush=True)
            if all((origin == "schedule", settings["modes"]["schedule"])):
                atomic(marker, {"date": now.date().isoformat(), "checked_at": now.isoformat()})
        else:
            result = {"status": "waiting", "next_check_seconds": settings["watch_interval_seconds"]}
            code = 10
        if once:
            return result, code
        first = False
        time.sleep(settings["watch_interval_seconds"])


def activity_command(arguments, activity):
    command = arguments.command
    if command == 'prepare':
        return prepare(activity, arguments.scope, arguments.origin)
    if command == 'status':
        return ({'as_of_only': True, 'catalog': load_catalog(activity), 'modes': config(activity)['modes']}, 0)
    if command == 'approve':
        return (approve(activity, arguments.confirm), 0)
    if command == 'resolve-conflict':
        return (resolve_conflict(activity, arguments.source, arguments.confirm), 0)
    if command == 'modes':
        with lock(activity / '.runtime/publication.lock'):
            settings = config(activity)
            settings['modes'][arguments.mode] = arguments.enabled == 'yes'
            atomic(activity / 'activity.json', settings)
        result = {'mode': arguments.mode, 'enabled': arguments.enabled == 'yes', 'next': 'Re-enable/startup reconciles current sources; running adapters recheck policy before initiating new work'}
        return (result, 0)
    if command == 'recover-lock':
        import psutil
        path = safe(activity, Path(activity) / '.runtime' / arguments.lock)
        owner = read(path)
        require(owner['host'] == socket.gethostname(), 'Live or foreign lock cannot be recovered')
        require(not psutil.pid_exists(owner['pid']), 'Live or foreign lock cannot be recovered')
        token = signature({'path': arguments.lock, 'owner': owner, 'bytes': digest_file(path)})
        if arguments.confirm != token:
            return ({'confirmation_required': True, 'lock': arguments.lock, 'owner': owner, 'token': token}, 0)
        require(read(path) == owner, 'Lock changed; preview again')
        path.unlink()
        return ({'recovered': arguments.lock}, 0)
    return foreground(activity, command, arguments.once)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, arguments in COMMAND_ARGUMENTS.items():
        command = commands.add_parser(name)
        if name not in ("init", "_worker"):
            command.add_argument("--activity", required=True)
        for argument, options in arguments:
            command.add_argument(argument, **options)
    arguments = parser.parse_args()
    require(not (ROOT / ".installing").exists(), "Update in progress; preserve files and resume the saved installation.")
    if arguments.command == "_worker":
        from copies.convert import run
        run(arguments.request)
        return 0
    if arguments.command == "init":
        result = init_activity(ROOT, arguments.name, arguments.approval_threshold)
        code = 0
    else:
        activity = ROOT / "activities" / Path(arguments.activity)
        safe(ROOT / "activities", activity)
        config(activity)
        if arguments.command == "lock-status":
            path = activity / ".runtime" / arguments.lock
            result = {"path": arguments.lock, "owner": read(path) if path.exists() else None}
            code = 0
        else:
            result, code = activity_command(arguments, activity)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (NonReady, OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"ready": False, "status": "non-ready", "error": str(error)}))
        raise SystemExit(20)
