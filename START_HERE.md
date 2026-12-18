# Working with a batch

[Set up the app](README.md#first-run-on-windows) before converting your first file.

## Add or update documents

Put PDF, DOCX, XLSX, and PPTX files directly in `Input`. Create the folder if needed.
Close open Office files. The converter skips temporary Office lock files and reports unsupported formats and subfolders.

Use the same filename to replace a version. A different filename starts a separate document.
Files such as `Budget.pdf` and `Budget.xlsx` get distinct output labels.

Double-click **Convert.cmd** and keep the window open.
Run it again to reuse verified exports or continue from saved progress.

## Read the results

Start with `Output/Conversion Summary.md`. Check each document’s status before relying on it.
Open the named folder and read the titled Markdown file or its numbered parts in order.
Review **Conversion Notes.md** for missing content and compare uncertain text or diagrams with the original.
For spreadsheets, inspect the relevant ranges in **Workbook Cells.jsonl**. The converter does not recalculate formulas.

Keep personal notes outside generated folders. Rename an edited folder before requesting a replacement.
The new summary links to preserved summary edits. See [recovery](.tasker/docs/RECOVERY.md) for conflicts and interruptions.

## Large files

Files over 50,000,000,000 bytes require your approval for that exact version.
Check the size and limits before approving. A changed or removed version loses its approval when detected.
Each run allows up to twelve processing passes per document, each lasting up to ten minutes.
Copying and export can take additional time. Follow the summary if another run is needed.

## Finish and clean up

1. Save your originals and move complete output folders to permanent storage outside the app.
2. Check that the Markdown opens and its image links work. Keep notes, details, and workbook files together.
3. Manually empty `Input` and `Output`, including the conversion summary. Stop active conversions and watchers.
4. Double-click **Clean Batch.cmd**. Review the retained file count and size.
5. Type `CLEAN` only when you can discard the working copies, saved progress, staging files, and batch history.

Cleanup is optional. Skip it if you still need to resume the batch.
If interrupted, run Clean Batch again before converting more files.

On Unix, use `./Convert.sh` and `./"Clean Batch.sh"` after [native setup](.tasker/docs/SETUP.md).
Full Debian conversion and recovery remain unverified.
