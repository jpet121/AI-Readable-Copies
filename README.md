# AI-Readable Copies

Use local document conversion to turn PDFs and Office files into Markdown with linked images and source references.

**Who it helps**

Analysts preparing documents for review or AI tools.

## Why it matters

Copying text by hand can separate a chart from its source.

Each document gets a folder with linked visuals and conversion notes.

## Quick start

1. Keep the hidden `.tasker` folder. Follow the [Windows instructions](#first-run-on-windows) or [Linux setup](.tasker/docs/SETUP.md).
2. Put a sample document in `Input` and [convert a batch](#convert-a-batch).
3. See [Start here](START_HERE.md) for the folder layout and how to update a batch.

**Expected result**

Open the Markdown copy and check a visual against the original.

## Limits

Check conversion notes before relying on extracted content.

## First run on Windows

1. Clone this repository or extract the source ZIP into a local, nonsynced folder. Keep the hidden `.tasker` directory.
2. Install Python 3.12 and LibreOffice.
3. Open PowerShell in the project folder. Adjust the LibreOffice path if needed, then run the setup command.

If you’re reinstalling, append `--asset-root` and the quoted absolute path of a new, empty folder outside the app. Keep the old folder until you verify the new installation.

```powershell
py -3.12 -B .tasker/scripts/setup.py --renderer "C:/Program Files/LibreOffice/program/soffice.com"
```

If `py` is unavailable, run `python --version`. With Python 3.12, replace `py -3.12` with `python` in the setup command.

Setup downloads software and models. Conversion runs locally afterward.
See [setup and transfer](.tasker/docs/SETUP.md) for other installation options and Linux setup notes.

## Convert a batch

1. Create `Input` if needed. Place `.pdf`, `.docx`, `.xlsx`, or `.pptx` files directly inside it.
2. Double-click **Convert.cmd**. The app creates `Output` and leaves your originals in place.
3. Open **Output/Conversion Summary.md** to see which files finished and which need attention.
4. Open a document folder and read its Markdown alongside **Conversion Notes.md**.

Before replacing an input, save the original and its entire output folder.
The link in Conversion Notes may break after a move or open a newer version.
Compare the original’s SHA-256 hash with `source_sha256` in `Details/provenance.json` to confirm a match.

| Source | What to check |
| --- | --- |
| PDF | Compare scanned text and complex tables with the source pages. OCR uses English. |
| Word | Review headings, notes, comments, and linked images. |
| Excel | Use `Workbook Cells.jsonl` for cell addresses and formulas. Cached values may be stale. |
| PowerPoint | Read slides with speaker notes and check diagrams against the originals. |

## Keep or clear the batch

Run **Convert.cmd** again to resume unfinished work or process changes.
The app keeps local working copies and checkpoints between runs.

**Clean Batch permanently removes retained batch data.** First save your originals and complete document folders elsewhere.
Verify the copies, manually empty `Input` and `Output`, then run **Clean Batch.cmd** and type `CLEAN` when prompted.
Installed tools, models, and unrelated activities stay in place.

See the [batch guide](START_HERE.md) for updates, large files, edited results, and interrupted cleanup.

## For agents and contributors

- [Agent workflow and command line](.tasker/TASKER.md) explains how to check readiness before using a conversion.
- [Recovery](.tasker/docs/RECOVERY.md) covers interrupted work and conflicts. If Read links fail in an archived summary, [find the saved document](.tasker/docs/RECOVERY.md#find-a-document-from-a-saved-summary).
- [Requirements](.tasker/docs/REQUIREMENTS.md) and [verification](.tasker/docs/VERIFICATION.md) describe expected behavior and test coverage.

[MIT license](LICENSE)
