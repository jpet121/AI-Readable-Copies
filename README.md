# AI-Readable Copies

Local document conversion for Windows and Debian Linux. Turn PDF, DOCX, XLSX and PPTX files into Markdown with linked images and source references.

## What it does

Search a report in a text editor or give an AI assistant just the pages or cells it needs.

When you review a figure, check its heading and units in the original. Each export includes conversion notes and a record of the source version.

- Read scanned pages with local English OCR. Follow links to images and page views.
- Find spreadsheet values by worksheet and cell address in `Workbook Cells.jsonl`. Formulas and recorded results stay separate.
- Resume interrupted work from checkpoints. Unchanged inputs can reuse verified exports.
- Process PDFs in sequence while Office files convert alongside them. Each PDF keeps separate pages, assets and limits.
- PDFs share one offline Docling worker per run. It closes when the run ends. A failure or configuration change requires a fresh worker.

## Quick start

Install Python 3.12 and LibreOffice. Download the [source ZIP](https://github.com/jpet121/AI-Readable-Copies/archive/refs/heads/main.zip) and extract it into a new, short local path. Keep the hidden `.tasker` folder. Follow [setup](.tasker/docs/SETUP.md) to download the required packages and models. Keep older installations separate.

1. On Windows, open `Convert.cmd`. On Debian Linux, run `./Convert.sh`.
2. The first run creates `Input` and `Output`. Place a copy of a closed document directly in `Input` and run Convert again.
3. Open `Output/Conversion Summary.md`. Follow the **Read** links in order and check the conversion notes.

## Check the result

Compare a heading, number or table with the original. Keep the Input and Output folders together so relative links keep working.

## Limitations

A ready result means the recorded extraction and integrity checks passed for that version. Check scans, charts and important figures against the original. The converter does not recalculate formulas. Deep folders can exceed Windows path limits.

## Guides and license

[Batch updates and cleanup](START_HERE.md) · [Recovery](.tasker/docs/RECOVERY.md) · [Agent workflow](.tasker/TASKER.md) · [MIT license](LICENSE)
