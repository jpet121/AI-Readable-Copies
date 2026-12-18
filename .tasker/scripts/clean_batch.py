"""Clear retained ordinary-batch data after the owner empties Input and Output."""
from pathlib import Path
from contextlib import ExitStack
from datetime import datetime, timezone
import argparse
import os
import re
import shutil
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import human_folders as human
from copies.store import NonReady, atomic, lock, read, require, safe, signature, stamp

LOCKS = ('conversion.lock', 'publication.lock', 'approval.lock')
TARGETS = ('activities/easy-button-library', '.runtime/human/staging',
           '.runtime/human/retired-split-cache', 'build/human-history',
           '.runtime/human/checkpoint.json', '.runtime/human/state.json')
PENDING = '.runtime/human/cleanup.pending.json'


def empty_public_folders(root):
    for name in ('Input', 'Output'):
        folder = safe(root, Path(root) / name, False)
        require(not folder.exists() or folder.is_dir(), name + ' must be a folder.')
        require(not folder.exists() or not any(folder.iterdir()),
                'Empty ' + name + ' manually after saving your files, then run Clean Batch again.')


def tree(root, target):
    entries, stack = [], [target]
    activity_runtime = human.internal(root, 'activities/easy-button-library/.runtime')
    while stack:
        path = safe(root, stack.pop())
        if path.parent == activity_runtime and path.name in LOCKS:
            continue
        info = path.stat()
        relative = path.relative_to(root).as_posix()
        if path.is_dir():
            entries.append([relative, 'directory', info.st_dev, info.st_ino])
            stack.extend(sorted(path.iterdir(), reverse=True))
        else:
            require(path.is_file(), 'Unsupported cleanup entry: ' + str(path))
            entries.append([relative, 'file', *stamp(path)])
    return entries


def preview(root):
    root = Path(root).absolute()
    human.core.validate_location(root)
    empty_public_folders(root)
    program = human.internal(root)
    require(not (program / '.installing').exists(), 'Update in progress; retry after installation.')
    state_path = safe(root, human.internal(root, '.runtime/human/state.json'), False)
    saved = read(state_path) if state_path.exists() else {}
    require(not saved.get('pending'), 'An output publication is unfinished. Recover it before cleaning.')
    targets = [safe(root, program / relative, False) for relative in TARGETS]
    human_runtime = safe(root, program / '.runtime/human', False)
    if human_runtime.exists():
        targets += [p for p in human_runtime.iterdir() if re.fullmatch(
            r'(?:summary-[a-f0-9]{32}|state\.json\.[a-f0-9]{32})\.tmp', p.name)]
    snapshots = [tree(root, p) for p in targets if p.exists()]
    paths = [p.relative_to(root).as_posix() for p in targets if p.exists()]
    files = [entry for entries in snapshots for entry in entries if entry[1] == 'file']
    return {'targets': paths, 'files': len(files), 'bytes': sum(entry[4] for entry in files),
            'token': signature([str(root), snapshots])}


def describe(plan):
    print('Clean completed batch: ' + str(plan['files']) + ' retained files, '
          + f"{plan['bytes'] / 1_000_000:.2f} MB.", flush=True)
    print('Removes the retained library, saved progress, staging, and batch history.', flush=True)
    print('Input and Output must be empty. App files and AI-Readable Media stay intact.', flush=True)


def engine_locks(root, stack):
    activity = safe(root, human.internal(root, 'activities/easy-button-library'), False)
    if not activity.exists():
        return
    config = safe(root, activity / 'activity.json', False)
    require(config.exists() or human.internal(root, PENDING).exists(), 'Unrecognized activity; preserve it for review.')
    if config.exists():
        modes = read(config)['modes']
        require(not modes['watch'] and not modes['schedule'], 'Disable activity watch/schedule before cleaning.')
    for name in LOCKS:
        path = safe(root, activity / '.runtime' / name, False)
        stack.enter_context(lock(path, timeout=0))


def remove_targets(root, plan):
    marker = safe(root, human.internal(root, PENDING), False)
    progress = {'schema': 1, 'started_utc': datetime.now(timezone.utc).isoformat(),
                'targets': plan['targets'], 'deleted': [], 'files': plan['files'], 'bytes': plan['bytes']}
    atomic(marker, progress)
    for relative in plan['targets']:
        empty_public_folders(root)
        target = safe(root, Path(root) / relative)
        tree(root, target)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        progress['deleted'].append(relative)
        atomic(marker, progress)
    receipt = {'schema': 1, 'completed_utc': datetime.now(timezone.utc).isoformat(),
               'removed_targets': progress['deleted'], 'files': plan['files'], 'bytes': plan['bytes']}
    atomic(human.internal(root, '.runtime/human/last-cleanup.json'), receipt)
    safe(root, marker).unlink()
    return receipt


def cleanup(root, *, confirmation=None, ask=None):
    root = Path(root).absolute()
    initial = preview(root)
    if not initial['targets'] and not human.internal(root, PENDING).exists():
        print('Nothing to clean. This app is ready for the next batch.', flush=True)
        return {'files': 0, 'bytes': 0}
    safe(root, human.internal(root, '.runtime/human'), False).mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        stack.enter_context(human.run_lock(root))
        engine_locks(root, stack)
        plan = preview(root)
        describe(plan)
        if ask is not None:
            answer = ask('After saving anything you need, type CLEAN to permanently clear this batch: ')
            require(answer.strip() == 'CLEAN', 'Cleanup canceled; no batch data was deleted.')
        else:
            require(confirmation == plan['token'], 'Preview this batch, then provide its exact confirmation token.')
        require(preview(root) == plan, 'Batch changed during confirmation; preview again.')
        result = remove_targets(root, plan)
    print('Batch cleaned. Add new files to Input when you are ready.', flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--interactive', action='store_true')
    mode.add_argument('--confirm')
    parser.add_argument('--preview', action='store_true')
    args = parser.parse_args()
    try:
        if args.preview or not (args.interactive or args.confirm):
            plan = preview(human.ROOT)
            describe(plan)
            print('Confirmation: ' + plan['token'])
        else:
            cleanup(human.ROOT, confirmation=args.confirm, ask=input if args.interactive else None)
        return 0
    except (NonReady, OSError, ValueError, KeyError, TypeError, EOFError) as error:
        print('NEEDS ATTENTION: ' + str(error), flush=True)
        return 10


if __name__ == '__main__':
    raise SystemExit(main())
