# Install in a new folder

Use Python 3.12 and local LibreOffice with Writer, Calc and Impress. Extract the complete distribution, including .tasker.
Choose a short, local, nonsynced folder. Preserve the old installation, including runtime.json, history and unfinished activities.
Do not merge two activity trees or copy a runtime pointer to a different machine.

Open a terminal in the extracted folder that contains Convert.cmd and Convert.sh. Setup downloads packages and OCR and layout models.
Conversion uses the verified local installation. Allow room for the models, working copies, rendered images and checkpoints.

## Windows

Adjust the executable path to match your installation.

```powershell
py -3.12 -B .tasker/scripts/setup.py --renderer "C:/Program Files/LibreOffice/program/soffice.com"
```

If the Windows launcher is unavailable, substitute the full path of your Python 3.12 executable.
The buttons can start through Python on PATH. Conversion itself runs through the interpreter selected at setup.

## Debian

```sh
python3.12 -B .tasker/scripts/setup.py --renderer /usr/bin/soffice
chmod +x Convert.sh "Clean Batch.sh"
```

## Reuse an existing installation

Add `--adopt --asset-root "/absolute/path/to/software"` to the setup command.
The folder must already contain .venv, models/MANIFEST.json, the pinned models and the tokenizer.
Setup verifies their identities. If verification fails, preserve the old installation and choose a fresh empty directory for new software.
Keep software outside the app. For a fresh installation, choose an empty directory.

## Check the installation

After setup, run Convert once to create Input and Output. Try a copy of a sample document before using a collection.
A Git clone also includes eight synthetic examples in `.tasker/tests/fixtures`.
Review [the batch guide](../../START_HERE.md).
