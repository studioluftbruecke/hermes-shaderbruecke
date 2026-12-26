"""Copy file hands over an export of the shader as it is now, never one from before a change."""

import pathlib
import sqlite3
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sb_fakes  # noqa: E402
from shaderbruecke import exporting, record, settings as settings_mod  # noqa: E402
from shaderbruecke.dashboard import library_api as api  # noqa: E402


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """The real exporter and proof over a harness that finds no difference."""
    settings = dict(sb_fakes.SETTINGS)
    db, base = sb_fakes.fresh_profile(tmp_path, monkeypatch)
    monkeypatch.setattr(settings_mod, "read_settings", lambda: dict(settings))
    monkeypatch.setattr(exporting, "harness", lambda expression, out_dir, timeout_s=90.0: {
        "ok": True, "checks": [{"mean": 0, "p99": 0}] * expression.count('"override"')})
    conn = sqlite3.connect(db)
    yield conn, base, sb_fakes.new_shader(db, base), settings
    conn.close()


def row(conn, base, shader_id, target, version=None):
    return next(r for r in api.targets_for(conn, base, shader_id, version)["targets"] if r["id"] == target)


def ready(conn, base, shader_id, target, version=None):
    """What the Export menu offers and what Copy file answers; both must say the same."""
    offered = row(conn, base, shader_id, target, version)
    answer = api.export_text(conn, base, shader_id, target, version)
    assert offered["exported"] is ("text" in answer), (offered, answer)
    assert offered["exported"] is (offered["proof"] is not None)
    if "text" not in answer:
        assert (answer["status"], answer["needs_export"]) == (409, True)
    return answer.get("text")


def tune(conn, base, shader_id, settings):
    api.set_values(conn, base, shader_id, {"sunHeight": 0.9})


def rename(conn, base, shader_id, settings):
    api.patch_meta(conn, base, shader_id, {"name": "SKY"})


def set_licence(conn, base, shader_id, settings):
    api.patch_meta(conn, base, shader_id, {"licence": "MIT"})


def name_the_author(conn, base, shader_id, settings):
    settings["author_name"] = "Ada"


def drop_the_credit(conn, base, shader_id, settings):
    settings["credit_line"] = False


@pytest.mark.parametrize("change, shows", [
    (tune, "options.sunHeight ?? 0.9"), (rename, "createSKYMaterial"), (set_licence, "Licence: MIT"),
    (name_the_author, "author Ada"), (drop_the_credit, None)])
def test_a_change_after_the_export_asks_for_a_new_one(lib, change, shows):
    conn, base, shader_id, settings = lib
    assert ready(conn, base, shader_id, "three") is None
    assert api.export_now(conn, base, shader_id, "three")["proof"]["verdict"] == "match"
    before = ready(conn, base, shader_id, "three")
    assert "options.sunHeight ?? 0.4" in before

    change(conn, base, shader_id, settings)
    assert ready(conn, base, shader_id, "three") is None, "the export from before the change is offered"
    api.export_now(conn, base, shader_id, "three")
    after = ready(conn, base, shader_id, "three")
    assert after != before and (shows is None or shows in after)


def test_going_back_to_the_exported_values_brings_the_export_back(lib):
    conn, base, shader_id, settings = lib
    api.export_now(conn, base, shader_id, "three")
    text = ready(conn, base, shader_id, "three")
    tune(conn, base, shader_id, settings)
    api.reset_values(conn, base, shader_id)
    assert ready(conn, base, shader_id, "three") == text


def test_changes_no_export_shows_keep_the_export(lib):
    conn, base, shader_id, _settings = lib
    api.export_now(conn, base, shader_id, "three")
    api.patch_meta(conn, base, shader_id, {"tags": ["sky"], "starred": True, "description": "dusk"})
    api.set_archived(conn, base, shader_id, True)
    assert ready(conn, base, shader_id, "three")


def test_an_older_version_and_the_agents_export_follow_the_same_rule(lib):
    conn, base, shader_id, settings = lib
    exported = exporting.export_shader(conn, base, shader_id, "shadertoy", settings=dict(settings))
    assert exported["success"] and ready(conn, base, shader_id, "shadertoy")
    sb_fakes.PLUGIN._render(conn, base, source=sb_fakes.SKY.replace("0.2 *", "0.3 *"), name="sky",
                            requested_id=shader_id, keep_iterating=True)
    assert ready(conn, base, shader_id, "shadertoy") is None
    assert ready(conn, base, shader_id, "shadertoy", version=1)
    api.set_values(conn, base, shader_id, {"sunHeight": 0.9}, version=1)
    assert ready(conn, base, shader_id, "shadertoy", version=1) is None


def test_the_handoff_is_written_from_the_current_values(lib):
    conn, base, shader_id, settings = lib
    api.export_now(conn, base, shader_id, "agent")
    assert "default 0.4" in api.export_text(conn, base, shader_id, "agent")["text"]
    tune(conn, base, shader_id, settings)
    assert "default 0.9 (tuned by the human" in api.export_text(conn, base, shader_id, "agent")["text"]


def test_an_export_of_an_earlier_plugin_version_is_made_again(lib):
    conn, base, shader_id, _settings = lib
    api.export_now(conn, base, shader_id, "three")
    proof = exporting.export_dir(base, shader_id, 1, "three") / exporting.PROOF_FILE
    proof.write_text('{"method": "three-harness", "verdict": "match", "why": "rendered"}', encoding="utf-8")
    assert ready(conn, base, shader_id, "three") is None


def test_a_fork_starts_without_its_parents_exports(lib):
    conn, base, shader_id, _settings = lib
    api.export_now(conn, base, shader_id, "three")
    forked = record.fork(conn, base, shader_id)
    assert ready(conn, base, forked["id"], "three") is None
