"""After an update the plugin's routes answer with the new code, without a restart of Hermes.

Hermes imports `dashboard/plugin_api.py` again when a file inside `dashboard/` changed. So every
release has to change the manifest there, and the newly imported file has to load the plugin's own
modules again instead of finding the old ones in `sys.modules`.
"""

import importlib.util
import json
import pathlib
import re
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
HERMES_NAME = "hermes_dashboard_plugin_shaderbruecke"


def yaml_version(root=ROOT):
    return re.search(r'(?m)^version: "([^"]+)"', (root / "plugin.yaml").read_text(encoding="utf-8")).group(1)


def test_the_dashboard_manifest_states_the_plugin_version():
    manifest = json.loads((ROOT / "dashboard" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest.get("version") == yaml_version()


def load_routes(root):
    """Import plugin_api.py the way Hermes does: by path, under one fixed name, evicting that name."""
    sys.modules.pop(HERMES_NAME, None)
    spec = importlib.util.spec_from_file_location(HERMES_NAME, root / "dashboard" / "plugin_api.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[HERMES_NAME] = module
    spec.loader.exec_module(module)
    return module


def settings_answer(module):
    route = next(r for r in module.router.routes if r.path == "/settings")
    return route.endpoint()["starter_prompt"]


@pytest.fixture
def own_modules():
    """The other tests' copy of the package is put aside and comes back afterwards."""
    before = dict(sys.modules)
    for name in [n for n in before if n.split(".")[0] == "shaderbruecke"]:
        del sys.modules[name]
    yield
    for name in set(sys.modules) - set(before):
        del sys.modules[name]
    sys.modules.update(before)


def test_an_updated_plugin_answers_with_the_new_code_and_the_old_routes_keep_theirs(tmp_path, monkeypatch,
                                                                                    own_modules):
    pytest.importorskip("fastapi")
    root = tmp_path / "shaderbruecke"
    shutil.copytree(ROOT, root, ignore=shutil.ignore_patterns("tests", "vendor", "docs", "__pycache__"))
    monkeypatch.setattr(sys, "path", [str(tmp_path), *sys.path])
    settings = root / "settings.py"
    original = settings.read_text(encoding="utf-8")
    answer = "\n\ndef read_settings(*args, **kwargs):\n    return {'starter_prompt': %s}\n"
    settings.write_text(original + answer % "True", encoding="utf-8")
    before = load_routes(root)
    assert settings_answer(before) is True

    settings.write_text(original + answer.replace("}", ", 'updated': 1}") % "False", encoding="utf-8")
    after = load_routes(root)
    assert settings_answer(after) is False, "the routes still run the code from before the update"
    assert settings_answer(before) is True, "a request still running in the old routes changed code"
