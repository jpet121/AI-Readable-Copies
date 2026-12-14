# Maintain local AI-readable copies

Start with [the ordinary workflow](../START_HERE.md). Use outer Input → Convert → named Output for daily work.
Keep technical files and history inside .tasker. Install verified machine software through SETUP.md. Treat hidden attributes as presentation, never security.

## Read canonical policies

- Read [REQUIREMENTS](docs/REQUIREMENTS.md) before changing required behavior or acceptance checks.
- Read [SETUP](docs/SETUP.md) for machine-specific dependencies, models, renderer, and local execution.
- Read [RECOVERY](docs/RECOVERY.md) for consent, edits, locks, interruptions, and preserved history.
- Read [FILES](docs/FILES.md) for stored artifacts, identities, and evidence boundaries.
- Route agents through [TASKER](TASKER.md) before content work or engineering changes.

## Run advanced commands

Run these commands from the outer folder on Windows:

```powershell
py -3.12 -B .tasker/scripts/launch.py engine init --name my-project
py -3.12 -B .tasker/scripts/launch.py engine prepare --activity my-project
py -3.12 -B .tasker/scripts/launch.py engine status --activity my-project
```

Use python3 in place of py -3.12 on Unix after native setup.
Place advanced originals in the originals directory returned by init. Preserve outer Input/Output for ordinary conversion.
Use prepare --scope for selected sources. Require exit zero, ready=true, and the returned pinned catalog before substantive work.
Treat status as last-known evidence. Read exit ten as non-ready or attention-needed; read exit twenty as invalid operation/setup.

Use launch.py ready --activity my-project -- followed by explicit consumer arguments to gate another command.
Require its consumer to use COPIES_TASK_CONTEXT and COPIES_PINNED_INDEX. Expect no consumer launch on non-ready preparation.
Use modes to change before-task/watch/schedule settings. Run enabled watch/schedule commands in the foreground; install no automatic service.
Read launch.py engine --help and each subcommand's --help for exact arguments.

## Keep evidence honest

Preserve historical profiles and fidelity notes; distinguish display reuse from fresh preparation for a new task.
Obtain actual file-specific consent above 50GB decimal. Preserve generated edits and require explicit conflict decisions.
Use bounded relevant text parts, assets, and workbook ranges. Reserve separate model instructions, answer, and visual capacity.
Keep actual person validation, representative-file fidelity, native Debian, huge-file throughput, and measured savings unproven without evidence.
Run synthetic checks with the verified interpreter from runtime.json and unittest discovery against .tasker/tests.
Keep originals, results, and checkpoints private. Publish source only; exclude private workspaces, installed software, and machine settings.
