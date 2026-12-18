# Where files live

Paths start at the repository root.

| Path | Purpose |
| --- | --- |
| `Input/` | Original documents supplied by the user |
| `Output/` | Conversion summary and export folders |
| `.tasker/scripts/` | Setup, launchers, export, cleanup, and agent commands |
| `.tasker/src/copies/` | Conversion engine and storage logic |
| `.tasker/tests/` | Automated tests and synthetic fixtures |
| `.tasker/runtime.json` | Machine-specific paths and hashes for installed dependencies |
| `.tasker/activities/easy-button-library/` | Working copies and results for the ordinary conversion batch |
| `.tasker/.runtime/human/` | Staging, progress, locks, and cleanup receipt |
| `.tasker/build/human-history/` | Prior exports retained for recovery |

Keep document folders intact when moving them outside the app.
Use [Clean Batch](../../START_HERE.md#finish-and-clean-up) to retire ordinary batch data.
Keep user files, activity data, installed software, and machine settings outside Git.
