"""The Desktop half embeds `lint_rules.json` as a constant; this fails when the copies drift.

A rule edited in `lint_rules.json` and not in `desktop/plugin.js` (or the reverse) would let a
shader that the server lints clean fail locally, or the other way round. Comparing the serialised
strings catches a changed pattern, severity, message or hint without running JavaScript.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PLUGIN_JS = (ROOT / "desktop" / "plugin.js").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT / "tests"))

from shaderbruecke import checks  # noqa: E402
from test_lint import BOUND, DEFINES, SAMPLES  # noqa: E402

RULES = json.loads((ROOT / "lint_rules.json").read_text(encoding="utf-8"))["rules"]


def js_escaped(text: str) -> str:
    """The text as it appears inside a single-quoted JS string (backslashes doubled)."""
    return json.dumps(text)[1:-1]


def test_every_rule_is_embedded_verbatim():
    for rule in RULES:
        assert f"id: '{rule['id']}'" in PLUGIN_JS, f"{rule['id']} missing from desktop/plugin.js"
        assert f"severity: '{rule['severity']}'" in PLUGIN_JS
        if rule.get("pattern"):
            assert js_escaped(rule["pattern"]) in PLUGIN_JS, f"pattern of {rule['id']} differs"
        assert js_escaped(rule.get("message", "")) in PLUGIN_JS, f"message of {rule['id']} differs"
        assert js_escaped(rule.get("hint", "")) in PLUGIN_JS, f"hint of {rule['id']} differs"


def test_no_extra_rule_lives_only_in_the_desktop_half():
    embedded = PLUGIN_JS.count("kind: '")
    assert embedded == len(RULES), (embedded, len(RULES))


def test_the_reserved_list_and_cap_are_documented_once():
    assert "const MAX_SLIDERS = 16" in PLUGIN_JS
    assert "iResolution" in PLUGIN_JS and "fragColor" in PLUGIN_JS


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the Desktop half's module")
def test_both_halves_find_the_same_in_the_same_time(tmp_path):
    fixtures = [path.read_text(encoding="utf-8") for path in sorted((ROOT / "tests" / "fixtures").glob("*.glsl"))]
    sources = [sample[kind] for sample in SAMPLES.values() for kind in ("good", "bad")] + fixtures
    sources += [BOUND.format(define) for define, _bounded in DEFINES]
    sources += ["for (int i = int(f(1, 2)); i < 4; i++) { for (int j = 0; j < n; j++) { } }",
                "for(" * 16000, "for(;" * 8000 + ")" * 8000]
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(sources), encoding="utf-8")
    proc = subprocess.run(["node", str(ROOT / "tests" / "lint_probe.mjs"), str(path)], capture_output=True,
                          text=True, timeout=120, env={"PATH": os.environ.get("PATH", ""), "TMPDIR": str(tmp_path)})
    assert proc.returncode == 0, proc.stderr[-2000:]
    answers = [json.loads(line) for line in proc.stdout.splitlines()]
    assert [a["findings"] for a in answers] == [[[f.rule, f.line] for f in checks.lint(s)] for s in sources]
    assert max(a["seconds"] for a in answers) < 2.0
