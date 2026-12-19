"""Start conversion or engine commands through the verified machine interpreter."""
from pathlib import Path
import os
import subprocess
import sys

sys.dont_write_bytecode = True
PROGRAM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROGRAM / 'src'))
from copies.store import NonReady, validated_runtime_settings


def _select_program(arguments):
    mode = next(iter(arguments), 'convert')
    targets = {'engine': PROGRAM / 'copies.py', 'convert': PROGRAM / 'scripts/human_folders.py',
        'ready': PROGRAM / 'scripts/with_ready.py', 'clean': PROGRAM / 'scripts/clean_batch.py'}
    target = targets.get(mode, targets['convert'])
    if not target.is_file():
        raise NonReady('Restore the missing program file: ' + target.name)
    if mode in targets:
        arguments = arguments[1:]
    return target, arguments


def launch(arguments):
    try:
        if (PROGRAM / '.installing').exists():
            raise NonReady('Update in progress. Preserve files and resume the saved installation.')
        interpreters = {'nt': '.venv/Scripts/python.exe', 'posix': '.venv/bin/python'}
        legacy = PROGRAM / interpreters[os.name]
        if not (PROGRAM / 'runtime.json').is_file() and not legacy.is_file():
            raise NonReady('Complete software setup first. Read .tasker/docs/SETUP.md.')
        settings = validated_runtime_settings()
        target, arguments = _select_program(arguments)
        environment = os.environ.copy()
        environment['PYTHONDONTWRITEBYTECODE'] = '1'
        environment['TIKTOKEN_CACHE_DIR'] = str(Path(settings['model_root']) / 'tokenizer')
        command = [str(settings['python']), '-B', '-X', 'utf8', str(target), *arguments]
        directory = PROGRAM.parent if PROGRAM.name == '.tasker' else PROGRAM
        result = subprocess.run(command, cwd=directory, env=environment)
        return result.returncode
    except (NonReady, OSError, ValueError, KeyError, TypeError) as error:
        if isinstance(error, NonReady) and str(error) == 'Invalid installed runtime path':
            error = NonReady(f'{error}. Rebind installed software on this machine using .tasker/docs/SETUP.md')
        print('NEEDS ATTENTION: ' + str(error), flush=True)
        return 20


if __name__ == '__main__':
    raise SystemExit(launch(sys.argv[1:]))
