"""Bind explicit workspace consent while distinguishing cloud files from aliases."""
from pathlib import Path
import json
import os

PROGRAM_ROOT = Path(__file__).resolve().parents[2]
WORKSPACE_ROOT = PROGRAM_ROOT.parent if PROGRAM_ROOT.name == '.tasker' else PROGRAM_ROOT
REPARSE_POINT = 0x400
CLOUD_TAGS = {0x9000001A | (number << 12) for number in range(16)}


def is_cloud_tag(tag):
    return type(tag) is int and tag in CLOUD_TAGS


def metadata_allowed(info, *, cloud_authorized):
    attributes = getattr(info, 'st_file_attributes', 0)
    tag = getattr(info, 'st_reparse_tag', 0)
    if attributes & REPARSE_POINT or tag:
        return cloud_authorized is True and is_cloud_tag(tag)
    return True


def cloud_path_authorized(path, *, include_ancestors=False):
    path = Path(path).absolute()
    root = WORKSPACE_ROOT.absolute()
    if '..' in path.parts:
        return False
    relative = '.tasker/.location-policy.json' if (root / '.tasker').is_dir() else '.location-policy.json'
    policy = root / relative
    try:
        info = policy.lstat()
        if any((policy.is_symlink(), policy.is_junction(), info.st_nlink != 1)):
            return False
        if not metadata_allowed(info, cloud_authorized=True):
            return False
        value = json.loads(policy.read_text(encoding='utf-8'))
        approved = Path(value['approved_workspace'])
        checks = (type(value.get('schema')) is int, value.get('schema') == 1,
                  value.get('allow_onedrive') is True, approved.is_absolute(),
                  '..' not in approved.parts, approved == root,
                  path.is_relative_to(root) or (include_ancestors and root.is_relative_to(path)))
        return all(checks)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return False


def component_allowed(path, *, include_ancestors=False):
    path = Path(path)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    try:
        if path.is_symlink() or path.is_junction():
            return False
        has_reparse = bool(getattr(info, 'st_file_attributes', 0) & REPARSE_POINT or getattr(info, 'st_reparse_tag', 0))
        authorized = cloud_path_authorized(path, include_ancestors=include_ancestors) if has_reparse else False
        return metadata_allowed(info, cloud_authorized=authorized)
    except OSError:
        return False


def validate_workspace(path):
    path = Path(path).absolute()
    if '..' in path.parts:
        raise ValueError('Workspace parent traversal refused')
    for item in [path, *path.parents]:
        if not component_allowed(item, include_ancestors=True):
            raise ValueError('Workspace has an alias or unsupported reparse location: ' + str(item))
    resolved = path.resolve()
    for key in ('OneDrive', 'OneDriveConsumer', 'OneDriveCommercial'):
        value = os.environ.get(key)
        if value and resolved.is_relative_to(Path(value).resolve()) and not cloud_path_authorized(path):
            raise ValueError('OneDrive workspace requires explicit owner approval bound to this project root in .location-policy.json')
