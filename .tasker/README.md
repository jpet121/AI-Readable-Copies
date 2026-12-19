# Maintain local AI-readable copies

Start with [the ordinary workflow](../START_HERE.md). Use outer Input → Convert → named Output for daily work.
After moving the useful results and manually emptying Input and Output, use Clean Batch.cmd and type CLEAN.
Use Clean Batch.sh on Unix after native setup; cleanup keeps application files and external media intact.
Keep technical files and history in `.tasker`. Follow SETUP.md to install verified software. Hiding files provides no security.

## Read canonical policies

- Read [OPERATING_PROFILE](docs/OPERATING_PROFILE.md) for operating choices and approval rules for synced folders.
- Read [REQUIREMENTS](docs/REQUIREMENTS.md) before changing required behavior or acceptance checks.
- Read [SETUP](docs/SETUP.md) for machine-specific dependencies, models, renderer, and local execution.
- Read [RECOVERY](docs/RECOVERY.md) for consent, edits, locks, interruptions, and preserved history.
- Read [FILES](docs/FILES.md) for stored artifacts, identities, and evidence boundaries.
- Route agents through [TASKER](TASKER.md) before content work or engineering changes.

## Run advanced commands

Follow [Activities](docs/ACTIVITIES.md#run-advanced-commands) for Windows and Unix commands, exit codes, and foreground watch settings.
Keep advanced originals in the directory returned by `init`. Reserve outer Input and Output for daily conversion.
Use `prepare --scope` to select sources. A status check alone cannot establish readiness.
Require exit zero, `ready=true`, and the pinned catalog before using content.
Follow the [consumer checks](docs/ACTIVITIES.md#gate-substantive-content-work) before launching a task.

## Keep evidence honest

Preserve historical profiles and fidelity notes; distinguish display reuse from fresh preparation for a new task.
Obtain file-specific consent above the configured threshold. Preserve generated edits and require explicit conflict decisions.
Use bounded relevant text parts, assets, and workbook ranges. Reserve separate model instructions, answer, and visual capacity.
Run [synthetic tests](docs/VERIFICATION.md) with the interpreter recorded in runtime.json.
Keep originals, results, and checkpoints private. Publish no workspace or installed service under this maintenance scope.
