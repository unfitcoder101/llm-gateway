"""Sandbox confinement: traversal, absolute paths, symlink escapes. (NOT a production sandbox.)"""
import os

import pytest

from agent.tools import MAX_READ, Sandbox, ToolError


@pytest.fixture
def box(tmp_path):
    root = tmp_path / "ws"
    root.mkdir()
    (root / "a.txt").write_text("hello")
    (root / "sub").mkdir()
    (root / "sub" / "b.txt").write_text("bee")
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP SECRET")
    return Sandbox(root), root, tmp_path


def test_normal_use(box):
    sb, root, _ = box
    assert sb.read_file("a.txt") == "hello" and sb.read_file("sub/b.txt") == "bee"
    assert sb.write_file("new/dir/c.txt", "x") == "wrote 1 characters to new/dir/c.txt"
    assert (root / "new" / "dir" / "c.txt").read_text() == "x"
    assert sb.list_dir(".") == "a.txt\nnew/\nsub/"
    assert sb.list_dir("sub") == "b.txt"


@pytest.mark.parametrize("path", ["../secret.txt", "sub/../../secret.txt", "a/../../secret.txt",
                                  "./../secret.txt", "sub/../../ws/../secret.txt"])
def test_dotdot_traversal_is_refused(box, path):
    sb, _, tmp = box
    with pytest.raises(ToolError, match="escapes"):
        sb.read_file(path)
    with pytest.raises(ToolError, match="escapes"):
        sb.write_file(path, "pwn")
    assert (tmp / "secret.txt").read_text() == "TOP SECRET"


def test_absolute_and_odd_paths_are_refused(box):
    sb, _, tmp = box
    for bad in (str(tmp / "secret.txt"), "/etc/passwd", "", "a\x00.txt"):
        with pytest.raises(ToolError):
            sb.read_file(bad)


def test_symlink_to_outside_file_is_refused_for_read_and_write(box):
    sb, root, tmp = box
    os.symlink(tmp / "secret.txt", root / "link.txt")
    with pytest.raises(ToolError, match="escapes"):
        sb.read_file("link.txt")
    with pytest.raises(ToolError, match="escapes"):
        sb.write_file("link.txt", "overwrite")
    assert (tmp / "secret.txt").read_text() == "TOP SECRET"           # nothing was written through it


def test_symlinked_directory_that_leaves_the_root_is_refused(box):
    sb, root, tmp = box
    os.symlink(tmp, root / "escape")                                   # points at the parent dir
    for call in (lambda: sb.read_file("escape/secret.txt"), lambda: sb.list_dir("escape"),
                 lambda: sb.write_file("escape/new.txt", "x"), lambda: sb.write_file("escape/sub/x", "x")):
        with pytest.raises(ToolError, match="escapes"):
            call()
    assert not (tmp / "new.txt").exists()


def test_dangling_symlink_pointing_outside_cannot_be_created_through(box):
    sb, root, tmp = box
    os.symlink(tmp / "does-not-exist-yet", root / "dangling")
    with pytest.raises(ToolError, match="escapes"):
        sb.write_file("dangling", "x")
    assert not (tmp / "does-not-exist-yet").exists()


def test_symlink_that_stays_inside_the_root_is_fine(box):
    sb, root, _ = box
    os.symlink(root / "a.txt", root / "alias.txt")
    assert sb.read_file("alias.txt") == "hello"


def test_root_given_as_a_symlink_is_resolved_once(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "f.txt").write_text("ok")
    os.symlink(real, tmp_path / "linkroot")
    assert Sandbox(tmp_path / "linkroot").read_file("f.txt") == "ok"


def test_limits_and_errors_are_tool_errors_not_crashes(box):
    sb, root, _ = box
    (root / "big.txt").write_text("x" * (MAX_READ + 1))
    with pytest.raises(ToolError, match="too large"):
        sb.read_file("big.txt")
    with pytest.raises(ToolError, match="content"):
        sb.write_file("w.txt", "y" * 30_000)
    with pytest.raises(ToolError, match="not a file"):
        sb.read_file("sub")
    with pytest.raises(ToolError, match="directory"):
        sb.write_file("sub", "x")
    with pytest.raises(ToolError, match="unknown tool"):
        sb.call("rm_rf", {})
    with pytest.raises(ToolError, match="bad arguments"):
        sb.call("read_file", {"nope": 1})
    with pytest.raises(ToolError):
        sb.call("read_file", ["a.txt"])
