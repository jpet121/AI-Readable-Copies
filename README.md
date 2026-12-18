# AI-Readable Copies

Convert PDFs, Word documents, Excel workbooks, and PowerPoint slides into Markdown on your computer.
Each document gets its own folder with linked visuals, source references, and conversion notes.
You can read the files yourself or give a local AI assistant access to selected results.

## First run on Windows

1. Clone this repository or extract the source ZIP into a local, nonsynced folder. Keep the hidden `.tasker` directory.
2. Install Python 3.12 and LibreOffice.
3. Open PowerShell in the project folder. Adjust the LibreOffice path if needed, then run the setup command.

```powershell
py -3.12 -B .tasker/scripts/setup.py --renderer "C:/Program Files/LibreOffice/program/soffice.com"
```

Setup downloads software and models. Conversion runs locally afterward.
See [setup and transfer](.tasker/docs/SETUP.md) for other installation options and Debian instructions.

## Convert a batch

1. Create `Input` if needed. Place `.pdf`, `.docx`, `.xlsx`, or `.pptx` files directly inside it.
2. Double-click **Convert.cmd**. The app creates `Output` and leaves your originals in place.
3. Open **Output/Conversion Summary.md** to see which files finished and which need attention.
4. Open a document folder and read its Markdown alongside **Conversion Notes.md**.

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
- [Recovery](.tasker/docs/RECOVERY.md) covers interrupted work and conflicts.
- [Requirements](.tasker/docs/REQUIREMENTS.md) and [verification](.tasker/docs/VERIFICATION.md) describe expected behavior and test coverage.

[MIT license](LICENSE)
