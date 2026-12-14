# AI Readable Copies

Convert local PDF, Word, Excel, and PowerPoint files into readable Markdown with linked supporting assets.
Preserve originals, previous results, manual edits, checkpoints, and source provenance.
Use a minimal Input → Convert → Output workflow; keep technical files under `.tasker`.

## Set up

Clone this repository or extract its source ZIP into a normal nonsynced folder.
Install Python 3.12 and LibreOffice. Run from the extracted folder on Windows:

```powershell
py -3.12 -B .tasker/scripts/setup.py --renderer "C:/Program Files/LibreOffice/program/soffice.com"
```

Use the renderer's actual installed path.
Read [setup](.tasker/docs/SETUP.md) for native Debian commands and transferring an existing collection.
Allow deliberate dependency and model downloads during setup; keep document conversion local afterward.
Install verified software outside this portable source folder.

## Convert

Create Input if missing and put supported documents directly inside it.
Double-click Convert.cmd on Windows, or run Convert.sh after native Unix setup.
Let the launcher create Output and missing working folders.
Read Output/Conversion Summary.md, then each named document's Markdown and Conversion Notes.
Keep images, notes, and workbook companions together.
Read [START_HERE.md](START_HERE.md) for updates, permissions, and preserved edits.

Require actual file-specific permission above 50,000,000,000 bytes.
Treat permission as a bounded attempt, never guaranteed throughput.
Inspect uncertain text, tables, diagrams, and recorded workbook caches against original sources.
Expect no fresh spreadsheet recalculation or guaranteed lossless conversion.

Read [agent operation](.tasker/TASKER.md), [advanced commands](.tasker/README.md),
[requirements](.tasker/docs/REQUIREMENTS.md), and [verification](.tasker/docs/VERIFICATION.md).
Retain native Debian execution and representative-file acceptance as unverified until actually performed.

Keep books, Input, Output, activity histories, runtime settings, models, software, and private maintenance records outside Git.
Supply your own documents after setup; ship only labeled synthetic test fixtures with this source.
