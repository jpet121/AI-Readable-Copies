#!/bin/sh
set -eu
tasker_root=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd -- "$tasker_root"
exec python3 -B .tasker/scripts/launch.py convert --interactive
