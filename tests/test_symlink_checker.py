# Author: Sheng-Wei (Ken) Peng <ken.shengwei.peng@gmail.com>
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or
# https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Ansible Project, 2026
"""Tests for symlink loop detection."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from packaging.version import Version as PypiVer

from antsibull_build.build_ansible_commands import _validate_package_dir
from antsibull_build.symlink_checker import check_symlink_loops


def test_clean_directory_tree(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "file.txt").write_text("hello", encoding="utf-8")
    (tmp_path / "a" / "b" / "nested.txt").write_text("world", encoding="utf-8")

    assert check_symlink_loops(tmp_path) == []


def test_valid_file_and_directory_symlinks(tmp_path: Path) -> None:
    target_dir = tmp_path / "real_dir"
    target_dir.mkdir()
    target_file = target_dir / "data.txt"
    target_file.write_text("ok", encoding="utf-8")

    # Valid file symlink
    os.symlink(target_file, tmp_path / "file_link")
    # Valid non-cyclic directory symlink and DAG diamond
    (tmp_path / "branch1").mkdir()
    (tmp_path / "branch2").mkdir()
    os.symlink(Path("..") / "real_dir", tmp_path / "branch1" / "dir_link")
    os.symlink(Path("..") / "real_dir", tmp_path / "branch2" / "dir_link")

    assert check_symlink_loops(tmp_path) == []


def test_dangling_symlink_is_ignored(tmp_path: Path) -> None:
    os.symlink("does_not_exist", tmp_path / "broken_link")

    assert check_symlink_loops(tmp_path) == []


def test_parent_directory_symlink_loop(tmp_path: Path) -> None:
    # Mirrors infinidat.infinibox 1.8.4 (infinidat/infinibox -> ..)
    collection_ns = tmp_path / "ansible_collections" / "infinidat"
    collection_ns.mkdir(parents=True)
    os.symlink("..", collection_ns / "infinibox")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 1
    assert "ansible_collections/infinidat/infinibox" in errors[0]
    assert ".." in errors[0]


def test_self_directory_symlink_loop(tmp_path: Path) -> None:
    sub = tmp_path / "pkg"
    sub.mkdir()
    os.symlink(".", sub / "self_loop")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 1
    assert "pkg/self_loop" in errors[0]


def test_mutual_directory_symlink_loop(tmp_path: Path) -> None:
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    os.symlink(Path("..") / "b", dir_a / "to_b")
    os.symlink(Path("..") / "a", dir_b / "to_a")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 1
    assert "b/to_a" in errors[0]


def test_direct_and_indirect_eloop_symlinks(tmp_path: Path) -> None:
    # Direct self-referencing symlink (ELOOP)
    os.symlink("self_eloop", tmp_path / "self_eloop")
    # Two-node symlink cycle (ELOOP)
    os.symlink("link_b", tmp_path / "link_a")
    os.symlink("link_a", tmp_path / "link_b")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 3
    assert any("self_eloop" in err for err in errors)
    assert any("link_a" in err for err in errors)
    assert any("link_b" in err for err in errors)


def test_symlink_to_ancestor_above_root(tmp_path: Path) -> None:
    pkg_root = tmp_path / "package"
    sub = pkg_root / "sub"
    sub.mkdir(parents=True)
    # Points to tmp_path (parent of pkg_root), which contains pkg_root
    os.symlink(tmp_path, sub / "escape")

    errors = check_symlink_loops(pkg_root)
    assert len(errors) == 1
    assert "sub/escape" in errors[0]


def test_indirect_real_subdir_cycle_via_earlier_symlink(tmp_path: Path) -> None:
    # 'a/to_z_sub' is visited before 'z/sub/to_z'; entering 'z/sub' via 'a/to_z_sub'
    # then following 'to_z' reaches real dir 'z' whose real child 'sub' is an ancestor.
    dir_a = tmp_path / "a"
    dir_z_sub = tmp_path / "z" / "sub"
    dir_a.mkdir()
    dir_z_sub.mkdir(parents=True)
    os.symlink(Path("..") / "z" / "sub", dir_a / "to_z_sub")
    os.symlink("..", dir_z_sub / "to_z")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 1
    assert "z/sub/to_z" in errors[0]


def test_diamond_dag_above_loop_is_linear(tmp_path: Path) -> None:
    # 20-level diamond DAG above a loop would take 2^20 traversals without memoization
    depth = 20
    for i in range(depth + 1):
        (tmp_path / f"l{i:02d}").mkdir()
    for i in range(depth):
        os.symlink(Path("..") / f"l{i + 1:02d}", tmp_path / f"l{i:02d}" / "left")
        os.symlink(Path("..") / f"l{i + 1:02d}", tmp_path / f"l{i:02d}" / "right")
    os.symlink("..", tmp_path / f"l{depth:02d}" / "loop")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 1
    assert f"l{depth:02d}/loop" in errors[0]


def test_root_edge_cases(tmp_path: Path) -> None:
    # Non-existent root
    assert check_symlink_loops(tmp_path / "missing") == []

    # Regular file root
    regular_file = tmp_path / "plain.txt"
    regular_file.write_text("data", encoding="utf-8")
    assert check_symlink_loops(regular_file) == []

    # Root itself is an ELOOP symlink
    loop_root = tmp_path / "loop_root"
    os.symlink("loop_root", loop_root)
    errors = check_symlink_loops(loop_root)
    assert len(errors) == 1
    assert "loop_root" in errors[0]


def test_validate_package_dir_passes_on_clean_tree(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    collection_dir = tmp_path / "ansible_collections" / "infinidat" / "infinibox"
    collection_dir.mkdir(parents=True)
    (collection_dir / "MANIFEST.json").write_text(
        '{"collection_info": {"namespace": "infinidat", "name": "infinibox",'
        ' "version": "1.8.4", "dependencies": {}}}',
        encoding="utf-8",
    )

    ok = _validate_package_dir(
        str(tmp_path),
        ansible_version=PypiVer("12.0.0"),
        ansible_core_version=PypiVer("2.19.0"),
    )
    assert ok is True
    assert capsys.readouterr().err == ""


def test_validate_package_dir_detects_symlink_loop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    collection_dir = tmp_path / "ansible_collections" / "infinidat" / "infinibox"
    nested_ns = collection_dir / "infinidat"
    nested_ns.mkdir(parents=True)
    (collection_dir / "MANIFEST.json").write_text(
        '{"collection_info": {"namespace": "infinidat", "name": "infinibox",'
        ' "version": "1.8.4", "dependencies": {}}}',
        encoding="utf-8",
    )
    os.symlink("..", nested_ns / "infinibox")

    ok = _validate_package_dir(
        str(tmp_path),
        ansible_version=PypiVer("12.0.0"),
        ansible_core_version=PypiVer("2.19.0"),
    )
    assert ok is False
    captured = capsys.readouterr()
    assert "ERROR: found symlink loop errors!" in captured.err
    assert "ansible_collections/infinidat/infinibox/infinidat/infinibox" in captured.err


def test_external_non_ancestor_symlink_is_not_traversed(tmp_path: Path) -> None:
    pkg_root = tmp_path / "package"
    pkg_root.mkdir()
    external_dir = tmp_path / "external"
    external_dir.mkdir()
    # A loop inside an unrelated external directory should not be traversed
    os.symlink(".", external_dir / "ext_loop")
    os.symlink(external_dir, pkg_root / "to_external")

    assert check_symlink_loops(pkg_root) == []


def test_deep_directory_tree_avoids_recursion_error(tmp_path: Path) -> None:
    # 400 nested directories would exceed Python's recursion limit with multi-frame recursion
    current = tmp_path
    for _ in range(400):
        current = current / "d"
        current.mkdir()
    os.symlink("..", current / "deep_loop")

    errors = check_symlink_loops(tmp_path)
    assert len(errors) == 1
    assert errors[0].endswith("/deep_loop -> ..")
