# Install or transfer AI-Readable Copies

For a fresh installation, extract the repository with its hidden .tasker directory and proceed to machine setup.

## Transfer an existing installation

Copy the complete outer folder, including hidden .tasker, Input, and Output.
Keep each document's Markdown, images, notes, and workbook companions together.
Preserve history and runtime.json. Rebind installed software on the new machine before conversion.

## Prepare the new machine
Install Python 3.12 and a local LibreOffice renderer for the destination platform.
Run setup from the copied outer folder on Windows:

```powershell
py -3.12 -B .tasker/scripts/setup.py --renderer "C:/Program Files/LibreOffice/program/soffice.com"
```

Use the renderer's actual installed path. Select an executable, never a document or source-supplied command.
Use deliberate software/model downloads during setup. Keep document conversion local and offline afterward.
Keep pinned requirements and the verified model inventory. Inspect setup errors before converting real files.
Install software outside the portable product; retain its verified paths and hashes in runtime.json.
Use --asset-root to choose another machine software directory.
Use --adopt only to verify an already installed environment, tokenizer, models, and renderer without downloading.

On Debian, install native Python and LibreOffice, then run:

```sh
python3 -B .tasker/scripts/setup.py --renderer /usr/bin/soffice
```

Retain native Debian acceptance as unperformed until the launcher, supported formats, transfer, and recovery actually run there.
Treat shell syntax checks as insufficient native conversion evidence.

## Verify before ordinary use
Run launch.py engine --help through py -3.12 on Windows or python3 on Unix.
Preserve complete activity folders and ordinary source files when copying a collection.
Try supported practice files through Convert before trusting the new installation.
Inspect text, formulas, notes, visuals, and source preservation. Retain failed or unavailable scope explicitly.
Read the interpreter path from runtime.json when running unittest discovery against .tasker/tests.
Use a normal nonsynced destination unless the owner approved that exact synced root.
Keep the trusted location policy bound to its genuine approved root. Infer no new permission from copied documents.
Read [RECOVERY.md](RECOVERY.md) for interrupted work and preserved versions.
