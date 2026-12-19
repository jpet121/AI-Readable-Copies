"""Clear retained ordinary-batch data after the owner empties Input and Output."""
from pathlib import Path
from contextlib import ExitStack
from datetime import datetime, timezone
import argparse
import re
from contextvars import ContextVar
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
    return _cleanup_plan(root, targets)


def _cleanup_plan(root, targets):
    snapshots = [tree(root, p) for p in targets if p.exists()]
    paths = [entries[0][0] for entries in snapshots]
    files = [entry for entries in snapshots for entry in entries if entry[1] == 'file']
    return {'targets': paths, 'snapshots': dict(zip(paths, snapshots)), 'files': len(files), 'bytes': sum(entry[4] for entry in files),
            'token': signature([str(root), snapshots])}


def describe(plan):
    print('Clean completed batch: ' + str(plan['files']) + ' retained files, '
          + f"{plan['bytes'] / 1_000_000:.2f} MB.", flush=True)
    print('Removes the retained library, saved progress, staging, and batch history.', flush=True)
    print('Input and Output must be empty. App files and AI-Readable Media stay intact.', flush=True)


def engine_locks(root, stack, owned):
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
        stack.enter_context(lock(path, timeout=0, cleanup=True))
        owned[path] = stamp(path)


class ApprovedRemoval:
    """Keep the one-path removal interface scoped to the confirmed inventory."""
    scope = ContextVar('cleanup_scope')

    def rmtree(self, target):
        root, entries, owned = self.scope.get()
        require(root / entries[0][0] == target, 'Unexpected cleanup target.')
        for relative, kind, *expected in reversed(entries):
            path = safe(root, root / relative)
            if kind == 'file':
                require(stamp(path) == expected, 'Changed file during cleanup.')
                path.unlink()
                continue
            require(stamp(path)[:2] == expected, 'Changed directory during cleanup.')
            for marker, identity in owned.items():
                if marker.parent == path:
                    require(stamp(safe(root, marker)) == identity, 'Changed lock.')
                    marker.unlink()
            path.rmdir()


shutil = ApprovedRemoval()


def validate_paths(root, paths, message):
    prefix = human.internal(root).relative_to(root)
    allowed = {(prefix / name).as_posix() for name in TARGETS}
    runtime = (prefix / '.runtime/human').as_posix()
    for name in paths:
        require(type(name) is str and (name in allowed or re.fullmatch(
            re.escape(runtime) + r'/(?:summary-[a-f0-9]{32}|state\.json\.[a-f0-9]{32})\.tmp', name)), message)
    require(len(set(paths)) == len(paths), message)


def recover_record(root, marker, *, partial=False):
    saved = read(marker)
    message = 'Incomplete or invalid cleanup record. Review it before retrying.'
    require(type(saved) is dict and type(saved.get('schema')) is int and saved['schema'] == 1, message)
    paths = saved.get('targets')
    require(type(paths) is list and paths, message)
    deleted = saved.get("deleted")
    require(type(deleted) is list and deleted == paths[:len(deleted)], message)
    require(partial or len(deleted) >= len(paths) - 1, message)
    require(all(type(saved.get(k)) is int and saved[k] >= 0 for k in ('files', 'bytes')), message)
    validate_paths(root, paths, message)
    return saved


def cleanup_progress(root, marker, plan):
    progress = {'schema': 1, 'started_utc': datetime.now(timezone.utc).isoformat(),
                'targets': plan['targets'], 'deleted': [], 'files': plan['files'], 'bytes': plan['bytes']}
    fingerprints = [signature(plan['snapshots'][name]) for name in plan['targets']]
    progress['fingerprints'] = fingerprints
    if marker.exists():
        prior = recover_record(root, marker, partial=True)
        offset = len(prior['deleted'])
        previous = prior.get('fingerprints', [])
        if (prior['targets'][offset:] == plan['targets']
                and isinstance(previous, list) and previous[offset:] == fingerprints
                and all(prior[key] >= plan[key] for key in ('files', 'bytes'))):
            return prior
    return progress


def remove_targets(root, plan, owned):
    marker = safe(root, human.internal(root, PENDING), False)
    if not plan['targets']:
        saved = recover_record(root, marker)
        return finish_receipt(root, marker, saved)
    progress = cleanup_progress(root, marker, plan)
    atomic(marker, progress)
    for relative in plan['targets']:
        empty_public_folders(root)
        target = safe(root, Path(root) / relative)
        require(tree(root, target) == plan['snapshots'][relative],
                'Batch changed during cleanup. Review remaining data before retrying.')
        if target.is_dir():
            token = shutil.scope.set((root, plan['snapshots'][relative], owned))
            try:
                shutil.rmtree(target)
            finally:
                shutil.scope.reset(token)
        else:
            target.unlink()
        progress['deleted'].append(relative)
        atomic(marker, progress)
    return finish_receipt(root, marker, progress)


def finish_receipt(root, marker, progress):
    receipt = {'schema': 1, 'completed_utc': datetime.now(timezone.utc).isoformat(),
               'removed_targets': progress['deleted'], 'files': progress['files'], 'bytes': progress['bytes']}
    if progress['deleted'] != progress['targets']:
        receipt['absent_on_retry'] = progress['targets'][len(progress['deleted']):]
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
        owned = {}
        engine_locks(root, stack, owned)
        plan = preview(root)
        describe(plan)
        if ask is not None:
            answer = ask('After saving anything you need, type CLEAN to permanently clear this batch: ')
            require(answer.strip() == 'CLEAN', 'Cleanup canceled; no batch data was deleted.')
        else:
            require(confirmation == plan['token'], 'Preview this batch, then provide its exact confirmation token.')
        require(preview(root) == plan, 'Batch changed during confirmation; preview again.')
        result = remove_targets(root, plan, owned)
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
