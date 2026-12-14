"""Gate an explicitly supplied consumer command on pinned ready preparation."""
from pathlib import Path
import argparse
import json
import os
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.dont_write_bytecode = True
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
from copies.core import prepare
from copies.store import safe, atomic, NonReady, require


def main():
    require(not (ROOT / ".installing").exists(), "Update in progress; preserve files and resume the saved installation.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--activity", required=True)
    parser.add_argument("--source", action="append")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    arguments = parser.parse_args()
    command = arguments.command[1:] if arguments.command[:1] == ["--"] else arguments.command
    require(bool(command), "Supply the explicit consumer command after --")
    activity = Path(arguments.activity)
    if not activity.is_absolute():
        activity = ROOT / "activities" / activity
    safe(ROOT / "activities", activity)
    result, code = prepare(activity, arguments.source, "before-task")
    if not all((code == 0, result.get("ready") is True, result.get("status") == "ready")):
        print(json.dumps(result, ensure_ascii=False))
        return code or 10
    directory = safe(activity, activity / ".runtime/task-contexts", False)
    directory.mkdir(exist_ok=True)
    context = directory / (uuid.uuid4().hex + ".json")
    atomic(context, result)
    environment = os.environ.copy()
    environment["COPIES_TASK_CONTEXT"] = str(context)
    environment["COPIES_PINNED_INDEX"] = result["catalog"]["index"]
    return subprocess.run(command, cwd=activity, env=environment, shell=False).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (NonReady, OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"ready": False, "error": str(error)}))
        raise SystemExit(20)
