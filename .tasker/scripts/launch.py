"""Choose an action only after confirming the local runtime."""

import subprocess
import sys
from pathlib import Path

PROGRAM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROGRAM / "src"))
from copies.store import NonReady, require, validated_runtime_settings


def launch(args):
    try:
        require(not (PROGRAM / ".installing").exists(), "Finish setup first")
        runtime = validated_runtime_settings()
        commands = {
            "engine": "copies.py",
            "ready": "scripts/with_ready.py",
            "convert": "scripts/human_folders.py",
            "clean": "scripts/clean_batch.py",
        }
        mode, *options = args or ["convert"]
        require(mode in commands, "Choose an installed action")
        target = PROGRAM / commands[mode]
        require(target.is_file() and (PROGRAM / "runtime.json").exists(), "Complete setup")
        return subprocess.run(
            [str(runtime["python"]), "-B", "-X", "utf8", str(target), *options], cwd=PROGRAM.parent
        ).returncode
    except (NonReady, ValueError, OSError) as error:
        print(f"{error}. See .tasker/docs/SETUP.md")
        return 20


if __name__ == "__main__":
    sys.exit(launch(sys.argv[1:]))
