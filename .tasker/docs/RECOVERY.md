# Recover useful work safely

Keep Input, Output, .tasker, and the last useful result when an operation needs attention.
Read the named outcome in Output/Conversion Summary.md and the document's Conversion Notes.md.
Retry saved unfinished work through Convert after correcting the located cause.
Keep edits outside generated folders; rename an edited output folder before asking for a replacement.
Preserve edited summaries and prior versions through the existing history route.

## Find a document from a saved summary

Open a preserved edit from the current summary. Find saved summaries under `.tasker/build/human-history/Summaries/`.
Keep the accompanying text and images together. Older Read links may still point to Output and break after a move.
Leave the saved summary in place. For a replaced export, look under
`.tasker/build/human-history/<document folder>/<timestamp-id>/`.
Check Conversion Notes and `Details/provenance.json` against the intended source before choosing a version.
If several folders share a name, compare `source_sha256` with the SHA-256 of the original file you want.
The same file can have exports from different conversion settings (`engine_profile`).
Archive timestamps tell you when a copy was saved. Check the document itself for edits before choosing one.
Summary and document archive IDs differ. Copy the entire document folder outside the app before cleanup if you need it.

## Inspect advanced state
Read .tasker/TASKER.md through a file-capable agent.
Use the hidden program's copies.py status command for read-only as-of activity state.
Prepare only the sources needed for a current task; consume its returned pinned catalog only after actual readiness.
Keep actual file-specific size permission and conflict-regeneration decisions separate from maintenance authorization.
Preview exact actions before any authorized confirmation.
Preserve live/foreign locks; inspect lock-status and confirm only an actual dead-local-lock recovery.
Keep current source/profile and saved effects under review before replaying interrupted actions.

## Locate old evidence
Keep earlier source/profile/generation identities unchanged; translate paths only when locating them.
Map prior product-root activities and .runtime prefixes beneath the current hidden .tasker root.
Resolve current native software through runtime.json. Recreate or verify setup before using a different machine.
Keep root Input and Output at their visible original locations.
Keep managed human-history files under .tasker/build/human-history for current recovery.
Old paths, test receipts and extraction profiles describe past runs. Verify readiness again.
Avoid resetting state, deleting originals/history, or mass-rewriting receipts to manufacture currentness.

## Resume interrupted cleanup

If Clean Batch stopped midway, keep Input and Output empty and rerun Clean Batch.
Review the remaining files and confirm again. Conversion stays blocked until cleanup finishes.
Do not delete the pending marker manually. Cleanup cannot restore files already removed.
Find the latest completion receipt in `.tasker/.runtime/human/last-cleanup.json`.
