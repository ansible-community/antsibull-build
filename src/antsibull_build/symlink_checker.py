# Author: Sheng-Wei (Ken) Peng <ken.shengwei.peng@gmail.com>
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or
# https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Ansible Project, 2026
"""Check directory trees for symlink loops."""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from _typeshed import StrPath

_DirKey = tuple[int, int]
_SymlinkInfo = tuple[_DirKey, str, str]
_WalkFrame = tuple[Iterator[os.DirEntry[str]], _DirKey, bool]


def _get_ancestor_dir_keys(root_real: str) -> set[_DirKey]:
    """Return (st_dev, st_ino) keys for root_real and all of its parent directories."""
    resolved = Path(root_real)
    keys: set[_DirKey] = set()
    for path in (resolved, *resolved.parents):
        try:
            st = path.stat()
        except OSError:
            continue
        keys.add((st.st_dev, st.st_ino))
    return keys


def _is_within_root(root_real: str, path_real: str) -> bool:
    """Return True if path_real is inside (or equal to) root_real."""
    try:
        return os.path.commonpath([root_real, path_real]) == root_real
    except ValueError:
        return False


def _format_symlink_path(
    entry_path: str, entry_name: str, root_real: str, root: str
) -> str:
    """Return a clean relative path for a symlink entry."""
    parent_real = os.path.realpath(os.path.dirname(entry_path))
    if _is_within_root(root_real, parent_real):
        physical_path = os.path.join(parent_real, entry_name)
        return Path(os.path.relpath(physical_path, root_real)).as_posix()
    return Path(os.path.relpath(entry_path, root)).as_posix()


def _sorted_entries(directory: str) -> list[os.DirEntry[str]]:
    """Return sorted directory entries while closing the directory handle immediately."""
    try:
        with os.scandir(directory) as it:
            return sorted(it, key=lambda entry: entry.name)
    except OSError:
        return []


class _SymlinkLoopChecker:
    """Iterative three-color DFS detector for directory and symlink-chain loops."""

    def __init__(self, root: str, root_real: str, root_key: _DirKey) -> None:
        self._root = root
        self._root_real = root_real
        self._root_key = root_key
        self._ancestors: set[_DirKey] = _get_ancestor_dir_keys(root_real)
        self._visited: set[_DirKey] = set()
        self._active_symlinks: list[_SymlinkInfo] = []
        self._errors: dict[_DirKey, str] = {}

    def check(self) -> list[str]:
        """Run the loop check starting from root and return sorted error messages."""
        stack: list[_WalkFrame] = [
            (iter(_sorted_entries(self._root)), self._root_key, False)
        ]

        while stack:
            entries_iter, dir_key, has_symlink = stack[-1]
            entry = next(entries_iter, None)
            if entry is None:
                stack.pop()
                if has_symlink:
                    self._active_symlinks.pop()
                self._ancestors.discard(dir_key)
                self._visited.add(dir_key)
                continue

            next_frame = self._process_entry(entry)
            if next_frame is not None:
                stack.append(next_frame)

        return sorted(self._errors.values())

    def _record_loop(self, key: _DirKey, display_path: str, target: str) -> None:
        if key not in self._errors:
            self._errors[key] = f"Symlink loop detected at {display_path} -> {target}"

    def _process_entry(self, entry: os.DirEntry[str]) -> _WalkFrame | None:
        if entry.is_symlink():
            return self._check_symlink(entry)
        if entry.is_dir(follow_symlinks=False):
            return self._check_subdir(entry)
        return None

    def _check_symlink(self, entry: os.DirEntry[str]) -> _WalkFrame | None:
        try:
            link_stat = entry.stat(follow_symlinks=False)
            target = os.readlink(entry.path)
        except OSError:
            return None

        link_key = (link_stat.st_dev, link_stat.st_ino)
        display_path = _format_symlink_path(
            entry.path, entry.name, self._root_real, self._root
        )

        try:
            target_stat = entry.stat(follow_symlinks=True)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                self._record_loop(link_key, display_path, target)
            return None

        if not stat.S_ISDIR(target_stat.st_mode):
            return None

        target_key = (target_stat.st_dev, target_stat.st_ino)
        if target_key in self._ancestors:
            self._record_loop(link_key, display_path, target)
            return None

        if target_key in self._visited:
            return None

        # Do not descend into external directories outside the checked root
        if not _is_within_root(self._root_real, os.path.realpath(entry.path)):
            return None

        self._ancestors.add(target_key)
        self._active_symlinks.append((link_key, display_path, target))
        return (iter(_sorted_entries(entry.path)), target_key, True)

    def _check_subdir(self, entry: os.DirEntry[str]) -> _WalkFrame | None:
        try:
            dir_stat = entry.stat(follow_symlinks=False)
        except OSError:
            return None

        dir_key = (dir_stat.st_dev, dir_stat.st_ino)
        if dir_key in self._ancestors:
            if self._active_symlinks:
                self._record_loop(*self._active_symlinks[-1])
            return None

        if dir_key in self._visited:
            return None

        self._ancestors.add(dir_key)
        return (iter(_sorted_entries(entry.path)), dir_key, False)


def check_symlink_loops(root_dir: StrPath) -> list[str]:
    """Check a directory tree for symlink loops and return error messages."""
    root = os.fspath(root_dir)
    try:
        root_stat = os.stat(root)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return [f"Symlink loop detected at {root}"]
        return []

    if not stat.S_ISDIR(root_stat.st_mode):
        return []

    root_real = os.path.realpath(root)
    root_key = (root_stat.st_dev, root_stat.st_ino)
    checker = _SymlinkLoopChecker(root, root_real, root_key)
    return checker.check()
