"""Launch a consumer only after a current, pinned scope check."""

import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / "src"))
from copies import core

ROOT = base
prepare = core.prepare


def main():
    core.require(not (ROOT / ".installing").exists(), "Update in progress")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--activity", required=True)
    p.add_argument("--source", action="append")
    p.add_argument("command", nargs=argparse.REMAINDER)
    opt = p.parse_args()
    folder = core.safe(base / "activities", base / "activities" / opt.activity)
    state, status = prepare(folder, opt.source)
    if status or state.get("ready") is not True or state.get("status") != "ready":
        print(json.dumps(state))
        return 10
    target = core.safe(folder, folder / ".runtime/task-contexts" / f"{uuid.uuid4().hex}.json", False)
    core.atomic(target, state)
    args = opt.command
    if args[:1] == ["--"]:
        args = args[1:]
    env = dict(os.environ, COPIES_TASK_CONTEXT=str(target), COPIES_PINNED_INDEX=state["catalog"]["index"])
    return subprocess.run(args, env=env, cwd=folder).returncode


if __name__ == "__main__":
    sys.exit(main())
