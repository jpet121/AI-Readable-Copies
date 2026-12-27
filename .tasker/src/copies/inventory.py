"""Read every model on each verification. Keep at most two hashes in flight."""

from concurrent.futures import ThreadPoolExecutor
from itertools import batched


def members(root):
    for directory in ("docling", "tokenizer"):
        for item in (root / directory).rglob("*"):
            if ".cache" in item.parts or item.name.endswith(".lock"):
                continue
            if item.is_file():
                if item.is_symlink() or not item.resolve().is_relative_to(root.resolve()):
                    raise ValueError("Model file outside the installed directory")
                yield item


def inventory(root, digest, deadline):
    results = {}
    with ThreadPoolExecutor(max_workers=2) as pool:
        for pair in batched(members(root), 2):
            tasks = [
                (path.relative_to(root).as_posix(), pool.submit(digest, path, deadline)) for path in pair
            ]
            for name, task in tasks:
                results[name] = task.result()
    return results
