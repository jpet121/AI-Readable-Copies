"""Workspace approval is a local decision bound to one root."""

import json
import os
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parents[3]


def is_cloud_tag(tag):
    return type(tag) is int and (tag & ~0xF000) == 0x9000001A


def metadata_allowed(info, *, cloud_authorized):
    tag = getattr(info, "st_reparse_tag", 0)
    if not tag and not getattr(info, "st_file_attributes", 0) & 1024:
        return True
    return cloud_authorized is True and is_cloud_tag(tag)


def cloud_path_authorized(path, *, include_ancestors=False):
    root = WORKSPACE_ROOT
    path = Path(path).absolute()
    if ".." in path.parts or not (path.is_relative_to(root) or include_ancestors and path in root.parents):
        return False
    policy = (root / ".tasker" if (root / ".tasker").is_dir() else root) / ".location-policy.json"
    try:
        if policy.is_symlink() or policy.is_junction() or policy.lstat().st_nlink != 1:
            return False
        if not metadata_allowed(policy.lstat(), cloud_authorized=True):
            return False
        rule = json.loads(policy.read_bytes())
        return (
            type(rule["schema"]) is int
            and rule["schema"] == 1
            and rule["allow_onedrive"] is True
            and Path(rule["approved_workspace"]) == root
        )
    except (ValueError, KeyError, OSError, TypeError):
        return False


def component_allowed(path, *, include_ancestors=False):
    path = Path(path)
    try:
        info = path.lstat()
        if path.is_symlink() or path.is_junction():
            return False
        if metadata_allowed(info, cloud_authorized=False):
            return True
        return metadata_allowed(
            info, cloud_authorized=cloud_path_authorized(path, include_ancestors=include_ancestors)
        )
    except FileNotFoundError:
        return True
    except OSError:
        return False


def validate_workspace(path):
    path = Path(path).absolute()
    if ".." in path.parts or not all(
        component_allowed(p, include_ancestors=True) for p in (*path.parents, path)
    ):
        raise ValueError("Use a local directory without links or reparse points")
    for name in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
        home = os.getenv(name)
        if home and path.resolve().is_relative_to(Path(home).resolve()) and not cloud_path_authorized(path):
            raise ValueError("OneDrive requires explicit approval for this folder")
