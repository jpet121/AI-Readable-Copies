"""Install machine prerequisites deliberately and publish their verified locations."""
import argparse
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import venv

sys.dont_write_bytecode = True
PROGRAM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROGRAM / 'src'))
from copies.chunks import digest_file
from copies.core import verify_model_assets
from copies.store import atomic, NonReady, _runtime_identity


def main():
    fingerprint = hashlib.sha256((PROGRAM / 'requirements.txt').read_bytes()
        + sys.implementation.cache_tag.encode() + sys.platform.encode()).hexdigest()[:16]
    home = Path(os.environ.get('LOCALAPPDATA', Path.home() / '.local/share'))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--asset-root', type=Path, default=home / 'AIReadableCopies/software' / fingerprint)
    parser.add_argument('--renderer', type=Path, required=True)
    parser.add_argument('--adopt', action='store_true', help='Verify existing prerequisites without installing or downloading.')
    arguments = parser.parse_args()
    assets = arguments.asset_root.expanduser().resolve()
    renderer = arguments.renderer.expanduser().resolve(strict=True)
    python = assets / ('.venv/Scripts/python.exe' if os.name == 'nt' else '.venv/bin/python')
    if not arguments.adopt:
        if (assets / ".venv").exists() or (assets / "models").exists():
            print("Warning: setup will update existing software or models in place. "
                  "To preserve them, use --asset-root with a new directory.", file=sys.stderr, flush=True)
        assets.mkdir(parents=True, exist_ok=True)
        if not python.exists():
            venv.EnvBuilder(with_pip=True).create(assets / '.venv')
        environment = os.environ.copy()
        environment.update({'HF_HOME': str(assets / 'models/setup-cache'), 'HF_HUB_DISABLE_TELEMETRY': '1',
            'TIKTOKEN_CACHE_DIR': str(assets / 'models/tokenizer'), 'PYTHONDONTWRITEBYTECODE': '1'})
        run = partial(subprocess.run, check=True, env=environment)
        run([str(python), '-B', '-m', 'pip', 'install', '-r', str(PROGRAM / 'requirements.txt')])
        run([str(python), '-B', '-c', 'from docling.cli.tools import app; app()', 'models', 'download',
            'layout', 'tableformer', 'rapidocr', '--output-dir', str(assets / 'models/docling'),
            '--rapidocr-backend-lang', 'onnxruntime:en'])
        run([str(python), '-B', '-c', "import tiktoken; tiktoken.get_encoding('o200k_base')"])
    models = assets / 'models'
    verify_model_assets(None, models, create=True)
    settings = {'schema': 1, 'asset_root': str(assets), 'python': str(python),
        'python_sha256': digest_file(python), 'model_root': str(models),
        'model_manifest_sha256': digest_file(models / 'MANIFEST.json'), 'renderer': str(renderer),
        'renderer_sha256': digest_file(renderer)}
    for path, expected in ((python, settings['python_sha256']),
            (models / 'MANIFEST.json', settings['model_manifest_sha256']), (renderer, settings['renderer_sha256'])):
        _runtime_identity(path, expected)
    atomic(PROGRAM / 'runtime.json', settings)
    print(json.dumps({'software_models_ready': True, 'runtime_pointer': str(PROGRAM / 'runtime.json'),
        'python': settings['python'], 'next': 'Try the practice files and read their conversion notes.'}))


if __name__ == '__main__':
    try:
        main()
    except (NonReady, OSError, ValueError, subprocess.CalledProcessError) as error:
        print('NEEDS ATTENTION: ' + str(error), file=sys.stderr)
        raise SystemExit(20)
