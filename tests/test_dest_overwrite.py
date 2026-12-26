"""`overwrite=true` replaces a project file in one step: when the new one cannot be written, the
user's file is still there, nothing half-written stays behind, and the answer says what failed.

The write really fails here: the process may write no more than 100 bytes per file, which the
system reports the way it reports a full disk.
"""

import contextlib
import json
import os
import pathlib
import resource
import sqlite3
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sb_fakes  # noqa: E402
from sb_fakes import PLUGIN  # noqa: E402
from shaderbruecke import exporting  # noqa: E402

MATCH = {"method": "fake", "verdict": "match", "why": "faked", "checks": [], "diff": None, "frames": []}


@contextlib.contextmanager
def no_room():
    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    resource.setrlimit(resource.RLIMIT_FSIZE, (100, hard))
    try:
        yield
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))


@pytest.fixture
def project(tmp_path, monkeypatch):
    """`export(**args)` and `share(**args)` into a project folder that has no room for the copy."""
    db, base = sb_fakes.fresh_profile(tmp_path, monkeypatch)
    monkeypatch.setattr(exporting, "prove", lambda *args, **kwargs: dict(MATCH))
    monkeypatch.setattr(PLUGIN.unattended, "unattended_reason", lambda ctx: None)
    shader_id = sb_fakes.new_shader(db, base)
    folder = tmp_path / "project"
    folder.mkdir()
    real = exporting.write_into

    def without_room(*args, **kwargs):
        with no_room():
            return real(*args, **kwargs)

    monkeypatch.setattr(exporting, "write_into", without_room)

    def export(**args):
        conn = sqlite3.connect(db)
        with contextlib.closing(conn):
            return exporting.export_shader(conn, base, shader_id, "three", dest_dir=str(folder),
                                           settings=dict(sb_fakes.SETTINGS), **args)

    def share(**args):
        return json.loads(PLUGIN.shader_library({"action": "share", "id": shader_id, "dest_dir": str(folder), **args}))

    return folder, {"export": (export, "SkyMaterial.js"), "share": (share, "sky.shaderbruecke.json")}


@pytest.mark.parametrize("action", ["export", "share"])
def test_a_failed_overwrite_leaves_the_users_file(project, action):
    folder, actions = project
    run, name = actions[action]
    (folder / name).write_text("the user's file")
    answer = run(overwrite=True)
    assert answer["success"] is False and "could not be written" in answer["error"], answer
    assert (folder / name).read_text() == "the user's file"
    assert os.listdir(folder) == [name], "a half-written file stayed behind"


@pytest.mark.parametrize("action", ["export", "share"])
def test_a_failed_new_file_leaves_nothing(project, action):
    folder, actions = project
    answer = actions[action][0]()
    assert answer["success"] is False and "could not be written" in answer["error"], answer
    assert os.listdir(folder) == []


@pytest.mark.skipif(os.getuid() == 0, reason="root writes into a read-only folder")
def test_a_folder_that_refuses_writes_is_a_sentence_and_changes_nothing(tmp_path):
    (tmp_path / "a.js").write_text("the user's file")
    tmp_path.chmod(0o555)
    try:
        with pytest.raises(ValueError, match="could not be written: Permission denied"):
            exporting.write_into(tmp_path, "a.js", b"new", overwrite=True)
    finally:
        tmp_path.chmod(0o755)
    assert (tmp_path / "a.js").read_text() == "the user's file"


def test_an_overwrite_replaces_the_file_and_leaves_no_other(tmp_path):
    (tmp_path / "a.js").write_text("old")
    assert exporting.write_into(tmp_path, "a.js", b"new", overwrite=True) == str(tmp_path / "a.js")
    assert (tmp_path / "a.js").read_bytes() == b"new" and os.listdir(tmp_path) == ["a.js"]
