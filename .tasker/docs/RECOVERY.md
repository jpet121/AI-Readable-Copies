# Resume safely

Keep originals, generated folders, local settings and hidden state together. Do not delete a lock or checkpoint to force progress.
Run Convert after correcting the reported cause. A saved previous export may belong to a different source version.

- If you edited an export, move that folder to a safe location before running Convert again.
- Find replaced exports in .tasker/build/human-history under the document label. Saved summary edits are under Summaries.
- Find managed earlier source versions under .tasker/activities/easy-button-library/.runtime/input-history.
- Compare the source SHA-256 with Details/provenance.json. Earlier summary links may point to current folders.
- If publication stopped, leave staging in place. The next run checks the pending record and verifies files before completing publication.
- If cleanup stopped, keep both public folders empty. Review and confirm the remaining cleanup. See .tasker/.runtime/human/last-cleanup.json for the completed receipt.

For an advanced activity, check lock-status first. Confirm recovery only for an identified, dead local process.
Use resolve-conflict to preview preserving an edited generation and creating a new one. Only the owner can confirm.
Keep all prior versions. Never use an old result as evidence of current readiness.
