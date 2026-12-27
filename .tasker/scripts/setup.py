"""Install local software in a fresh directory or verify an existing installation."""

import argparse
import os
import subprocess
import sys
import uuid
import venv
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
from copies.core import verify_model_assets
from copies.store import _runtime_identity, atomic, digest_file, require


def provision(root, python):
    require(not root.exists() or not any(root.iterdir()), "Select a new empty asset directory")
    require(sys.version_info[:2] == (3, 12), "Use Python 3.12 for setup")
    venv.create(root / ".venv", with_pip=True)
    models = root / "models"
    env = dict(
        os.environ,
        HF_HOME=str(models / "setup-cache"),
        TIKTOKEN_CACHE_DIR=str(models / "tokenizer"),
        HF_HUB_DISABLE_TELEMETRY="1",
    )

    def run(*args):
        subprocess.run([str(python), "-B", *args], env=env, check=True)

    run("-m", "pip", "install", "-r", str(BASE / "requirements.txt"))
    run(
        "-c",
        "from docling.cli.tools import app; app()",
        "models",
        "download",
        "layout",
        "tableformer",
        "rapidocr",
        "--rapidocr-backend-lang",
        "onnxruntime:en",
        "--output-dir",
        str(models / "docling"),
    )
    run("-c", 'import tiktoken; tiktoken.get_encoding("o200k_base")')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--asset-root", type=Path)
    parser.add_argument("--renderer", required=True, type=Path)
    parser.add_argument("--adopt", action="store_true")
    args = parser.parse_args()
    home = Path(os.getenv("LOCALAPPDATA", Path.home() / ".local/share"))
    root = (args.asset_root or home / "AIReadableCopies" / uuid.uuid4().hex[:12]).expanduser().resolve()
    require(not root.is_relative_to(BASE.parent), "Store prerequisites outside this folder")
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    renderer = args.renderer.resolve(strict=True)
    models = root / "models"
    if not args.adopt:
        provision(root, python)
    verify_model_assets(None, models, create=not args.adopt)
    result = dict(
        schema=1, asset_root=str(root), python=str(python), renderer=str(renderer), model_root=str(models)
    )
    for key, path in [
        ("python", python),
        ("renderer", renderer),
        ("model_manifest", models / "MANIFEST.json"),
    ]:
        result[key + "_sha256"] = digest_file(path)
        _runtime_identity(path, result[key + "_sha256"])
    check = (
        "import sys,importlib.metadata as m; assert sys.version_info[:2]==(3,12); assert all(m.version(k)==v for k,v in "
        + repr(
            [tuple(row.split("==")) for row in (BASE / "requirements.txt").read_text().splitlines() if row]
        )
        + "); import pypdfium2,lxml"
    )
    subprocess.run([str(python), "-B", "-c", check], check=True)
    atomic(BASE / "runtime.json", result)
    print("Setup complete. Try practice files before processing a collection.")


if __name__ == "__main__":
    main()
