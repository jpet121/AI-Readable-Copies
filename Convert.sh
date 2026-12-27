#!/bin/sh
cd "$(dirname "$0")" || exit 20
exec python3 -B .tasker/scripts/launch.py convert --interactive
