# AI-Readable Copies

Create local Markdown copies from PDF, Word, Excel and PowerPoint files. Keep your source files together with their exported folders.
Each folder includes conversion notes and a record of the source version.

Download the [source ZIP](https://github.com/jpet121/AI-Readable-Copies/archive/refs/heads/main.zip) and extract it to a short, local path.
Keep the hidden `.tasker` folder. Install Python 3.12 and LibreOffice, then follow the setup guide below.
Run Convert once to create `Input` and `Output`. Place copies of your files in `Input` and run Convert again.
Open `Output/Conversion Summary.md` to review the results.

- [Install the prerequisites](.tasker/docs/SETUP.md)
- [Convert, update and retire a batch](START_HERE.md)
- [Recover interrupted work](.tasker/docs/RECOVERY.md)
- [Use the agent interface](.tasker/TASKER.md)

This is a separate installation. Keep existing work and previous software intact.
Use a short, local path. Windows path limits can affect large collections and deeply nested Office profiles.
The converter uses English OCR, local models and a local Office renderer.
A ready result means that the recorded extraction and integrity checks passed for the observed version.
Always verify sensitive information and visually complex content against its source.

[MIT license](LICENSE)

## PDF batches

During one conversion, PDFs share one offline Docling pipeline. The app processes PDFs one at a time and can convert Office documents alongside them. Each PDF keeps separate pages, assets, checkpoints and limits. The worker closes when the run ends. A failed worker or changed processing configuration requires a fresh worker. An unchanged repeat reuses verified exports without starting Docling.
