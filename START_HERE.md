# Convert a local batch

Use a new, nonsynced folder with a short path. Keep your existing installation and its data separate.
Complete [setup](.tasker/docs/SETUP.md). Run Convert once to create `Input` and `Output`.

1. Copy a PDF, DOCX, XLSX or PPTX file directly into Input. Close the source application.
2. On Windows, open **Convert.cmd**. On Debian, run `./Convert.sh`.
3. Read **Output/Conversion Summary.md**. Follow the **Read** links from left to right. Start with the unnumbered file, then open the numbered parts.
4. Compare the copy with the original, especially tables, scans, diagrams and speaker notes. Check Conversion Notes and the content inventory for omissions.
5. Save the whole output folder with its images and original. For large spreadsheets, search `Workbook Cells.jsonl` by sheet name and cell address. It preserves formulas, formats and recorded values without recalculating them.

To update a document, save the prior original and its output first. Reuse the same input name, then run Convert.
If you edit an output, rename that folder before asking for a replacement. Keep personal notes outside generated files.
A relative link can point at a newer source. Check the original against source_sha256 in Details/provenance.json.
Keep historical copies separate from current work.

## If something stops

Exit 10 means review the summary. Exit 20 means correct setup or arguments.
Keep Input, Output and the entire .tasker folder. Correct the reported problem, then run Convert again.
The app keeps completed work and checks revisions before reuse. Large jobs may need another run.
Files over 50,000,000,000 bytes require your approval for that exact version. You can decline.
Each run allows up to 12 processing passes per source. Each pass defaults to 600 seconds.
For previous versions, conflicts or locks, see [recovery](.tasker/docs/RECOVERY.md).

## Finish and clean up

**Clean Batch permanently deletes retained snapshots, conversion progress and ordinary batch history.**

Back up all your originals and entire exported folders outside this app. Verify those copies.
Move the contents of Input and Output elsewhere yourself. Leave both directories empty.
Close running activities. On Windows open **Clean Batch.cmd**. On Debian run `./"Clean Batch.sh"`.
Only type CLEAN after checking the displayed scope. No documents are removed from Input or Output by that command.
If cleanup stops, keep both folders empty and rerun Clean Batch before conversion.
