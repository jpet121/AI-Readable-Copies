"""Exercise the interactive Windows launchers in a disposable, fixture-only build."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import unquote

PROGRAM = Path(__file__).resolve().parents[1]
SAMPLES = {
    'chart-notes.pptx': 'Q2 is twice Q1',
    'digital.pdf': 'ALPHA-42',
    'formulas.xlsx': '=B1+$C$1',
    'instructions.docx': '25 degrees',
    'scanned.pdf': '42 dollars',
    'values.xlsx': '=Rate*100',
    'visual-hidden.pptx': 'keep source references',
    'visual.docx': 'quarterly chart',
}


def inventory(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


def launch(root, name, expected=0, answer='', message=''):
    print(f'Running {name}', flush=True)
    result = subprocess.run(
        ['cmd.exe', '/d', '/c', 'call', name], cwd=root, timeout=1200,
        input=answer + '\n\n', capture_output=True, text=True, encoding='utf-8', errors='replace')
    print(result.stdout, result.stderr, f'Exit {result.returncode}', flush=True)
    if result.returncode != expected:
        for notes in (root / 'Output').glob('*/Conversion Notes.md'):
            print(notes.read_text(encoding='utf-8'))
        raise AssertionError(f'{name} expected exit {expected}, got {result.returncode}')
    assert message in result.stdout, message


def check_book(folder, record, expected, original):
    assert record['engine_status'] == 'ready' and not record['historical'], folder.name
    assert record['source_sha256'] == original, folder.name
    files = inventory(folder)
    files.pop('Details/export.json')
    assert files == record['files'], folder.name
    assert json.loads((folder / 'Details/export.json').read_bytes()) == record
    assert 'Status: ready.' in (folder / 'Conversion Notes.md').read_text(encoding='utf-8')
    text = (folder / (folder.name + '.md')).read_text(encoding='utf-8')
    images = re.findall(r'!\[.*?\]\((.*?)\)', text)
    for link in images:
        image = (folder / unquote(link)).resolve(strict=True)
        assert image.is_relative_to(folder) and image.is_file() and image.stat().st_size, link
    if record['input_name'].endswith('.xlsx'):
        cells = (folder / 'Workbook Cells.jsonl').read_bytes().splitlines()
        assert any(c.get('formula') == expected and c['result_status'] == 'cached/unverified'
                   for c in map(json.loads, cells)), folder.name
    else:
        assert expected in text, folder.name
        assert images or folder.name == 'instructions', folder.name
    print(f'{folder.name}: ready, verified contents and {len(images)} linked images')


def verify_exports(root, originals):
    output = root / 'Output'
    state = json.loads((root / '.tasker/.runtime/human/state.json').read_bytes())
    assert not state['pending'] and set(state['books']) == set(SAMPLES)
    assert inventory(root / 'Input') == originals
    summary = output / 'Conversion Summary.md'
    assert hashlib.sha256(summary.read_bytes()).hexdigest() == state['summary_sha256']
    report = summary.read_text(encoding="utf-8")
    assert report.count("| Converted |") == len(SAMPLES)
    for sample in SAMPLES:
        stem = Path(sample).stem
        assert f"| {stem} | [Read]({stem}/{stem}.md) | Converted |" in report.splitlines(), sample
    assert {p.name for p in output.iterdir()} == {Path(n).stem for n in SAMPLES} | {summary.name}
    for name, expected in SAMPLES.items():
        check_book(output / Path(name).stem, state['books'][name], expected, originals[name])


def clean(root, before):
    for name in ('Input', 'Output'):
        snapshot = inventory(root)
        launch(root, 'Clean Batch.cmd', 10, message='Empty ' + name)
        assert inventory(root) == snapshot, 'Rejected cleanup changed files'
        (root / name).rename(root.parent / name)
        (root / name).mkdir()
    launch(root, 'Clean Batch.cmd', answer='CLEAN', message='Batch cleaned')
    human = root / '.tasker/.runtime/human'
    receipt = json.loads((human / 'last-cleanup.json').read_bytes())
    assert receipt['files'] > 0 and receipt['bytes'] > 0
    print('Cleanup receipt:', receipt)
    remaining = inventory(root)
    assert set(remaining) - set(before) == {
        '.tasker/.runtime/human/run.lock', '.tasker/.runtime/human/last-cleanup.json'}
    assert before.items() <= remaining.items()
    launch(root, 'Clean Batch.cmd', message='Nothing to clean')
    assert inventory(root) == remaining
    for folder in ('Input', 'Output', '.tasker/activities'):
        assert not any((root / folder).iterdir()), folder
    for target in receipt['removed_targets']:
        assert not (root / target).exists(), target
    print('Verified both refusal cases, empty batch, preserved app files and repeat cleanup.')


def main():
    if os.name != 'nt' or not __debug__:
        raise RuntimeError('Run on Windows with assertions enabled')
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve() / 'AI-Readable Copies'
        app = root / '.tasker'
        app.mkdir(parents=True)
        for name in ('Convert.cmd', 'Clean Batch.cmd'):
            shutil.copy2(PROGRAM.parent / name, root)
        for name in ('src', 'scripts'):
            shutil.copytree(PROGRAM / name, app / name)
        for name in ('copies.py', 'requirements.txt', 'runtime.json'):
            shutil.copy2(PROGRAM / name, app)
        before = inventory(root)
        fixtures = PROGRAM / 'tests/fixtures'
        originals = inventory(fixtures)
        assert set(originals) == set(SAMPLES)
        shutil.copytree(fixtures, root / 'Input')
        launch(root, 'Convert.cmd')
        verify_exports(root, originals)
        exports = inventory(root / "Output")
        clean(root, before)
        assert inventory(root.parent / "Output") == exports, "Cleanup changed moved exports"
        assert inventory(root.parent / 'Input') == originals
        assert inventory(fixtures) == originals


if __name__ == '__main__':
    main()
