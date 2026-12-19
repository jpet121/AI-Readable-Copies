# Advanced activities and content readiness

Start with [TASKER.md](../TASKER.md).

## Run advanced commands

Run from the outer folder after setup:

```powershell
py -3.12 -B .tasker/scripts/launch.py engine init --name my-project

py -3.12 -B .tasker/scripts/launch.py engine prepare --activity my-project

py -3.12 -B .tasker/scripts/launch.py engine status --activity my-project
```

On Unix, replace `py -3.12` with `python3` after native setup.
Place advanced originals in init's returned originals directory; keep outer Input/Output for ordinary conversion.
Treat status as last-known evidence. Interpret exit ten as attention-needed and twenty as invalid operation or setup.
Use launch.py ready --activity my-project -- followed by explicit consumer arguments.
Consumers must use `COPIES_TASK_CONTEXT` and `COPIES_PINNED_INDEX`. Launch only after successful preparation.
Use `modes` for before-task, watch and schedule settings. Run enabled watchers and schedules in the foreground without installing a service.
Read launch.py engine --help and each subcommand's --help for exact arguments.
Run synthetic checks through runtime.json's verified interpreter; keep test fixtures with their tests.

## Gate substantive content work

1. Identify the requested internal activity and source scope. Preserve existing activity names and stored generations.
2. Run py -3.12 -B .tasker/scripts/launch.py engine prepare --activity NAME --origin before-task from the outer root.
3. Add --scope with relevant relative source paths when only selected sources are needed.
4. Require exit zero and ready=true. Reject missing, malformed, pending, failed, partial, stale, or disabled outcomes.
5. Defer the requested non-ready task. Permit independent ready sources only through a separately scoped task.
6. Use the returned pinned catalog, then relevant text parts, exact workbook ranges, and selected visual assets.
7. Read source/profile-matched QUALITY_NOTES.md when present. Inspect original or rendered visuals for precision-sensitive material.
8. Obtain the owner's explicit choice before using an original or historical fallback; name its limitations and actor.

Show required source size, version, threshold, and resource limits before requesting actual consent.
Confirm only the displayed token after permission; prepare again. Reapprove changed or removed observed versions.
Approval covers one bounded attempt.
Keep text parts within 200,000 recorded-tokenizer tokens including headers. Reserve separate model instruction, output, and visual headroom.
Keep cached workbook results unverified; claim no fresh recalculation without execution evidence.
