"""No paste stalls the server or the Lab: reading 64 KB costs about the same whatever is in it.

Python's `re` holds the interpreter while it runs, so one slow pattern stops every chat in the process.
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT / "tests"))

from regex_attacks import SIZE, attacks, desktop_patterns, python_patterns  # noqa: E402
from shaderbruecke import checks, library, record  # noqa: E402

LIMIT_S = 0.2
MAIN = "void mainImage(out vec4 fragColor, in vec2 fragCoord) { fragColor = vec4(1.0); }\n"


def run(pattern: str, flags: int, how: str, text: str) -> None:
    compiled = re.compile(pattern, flags)
    if how in ("sub", "split"):
        getattr(compiled, how)(*(("", text) if how == "sub" else (text,)))
    else:
        found = getattr(compiled, how)(text)
        if how == "finditer":
            for _ in found:
                pass


def cost(work) -> float:
    """CPU seconds of the fastest of up to three runs; a slow first run is not repeated for long."""
    best = float("inf")
    for _ in range(3):
        started = time.process_time()
        work()
        best = min(best, time.process_time() - started)
        if best < LIMIT_S / 4 or best > 10 * LIMIT_S:
            break
    return best


def test_the_patterns_of_a_paste_are_found():
    python, desktop = {p for p, _flags, _how in python_patterns()}, {p for p, _flags in desktop_patterns()}
    assert library._MAIN_RE.pattern in python and checks._NUMBER_RE.pattern in python
    assert record._SLIDER_RE.pattern in python and len(python) > 25
    assert any("@slider" in p for p in desktop) and any("0-9a-fA-F" in p for p in desktop) and len(desktop) > 12
    assert any(text.startswith("void main(\n\n") for text in attacks(library._MAIN_RE.pattern))


@pytest.mark.parametrize("pattern, flags, how", python_patterns())
def test_no_python_pattern_is_slow_on_a_64_kb_run(pattern, flags, how):
    for text in attacks(pattern):
        seconds = cost(lambda: run(pattern, flags, how, text))
        assert seconds < LIMIT_S, f"{seconds:.2f} s on {text[:30]!r} ... {text[-12:]!r}"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the Desktop half's patterns")
def test_no_desktop_pattern_is_slow_on_a_64_kb_run(tmp_path):
    jobs = [{"pattern": pattern, "flags": flags, "texts": attacks(pattern)} for pattern, flags in desktop_patterns()]
    path = tmp_path / "jobs.json"
    path.write_text(json.dumps(jobs), encoding="utf-8")
    proc = subprocess.run(["node", str(ROOT / "tests" / "regex_probe.mjs"), str(path)], capture_output=True, text=True,
                          timeout=170, env={"PATH": os.environ.get("PATH", "")})
    assert proc.returncode == 0, proc.stderr[-2000:]
    answers = [json.loads(line) for line in proc.stdout.splitlines()]
    assert len(answers) == len(jobs)
    assert not [a for a in answers if a["seconds"] >= LIMIT_S]


def fill(piece: str) -> str:
    return piece * (SIZE // len(piece) - len(MAIN) // len(piece) - 60)


PASTES = {
    "a #define with a long value": MAIN + "#define A 1" + fill(" ") + "x",
    "void main( and blank lines": "uniform float u_time;\nvoid main(" + fill("\n") + "x",
    "thousands of slider declarations": "// @slider a 0..1 = 0.5\n" + MAIN + fill("float a;\n"),
    "thousands of findings": MAIN + fill("varying\n"),
    "thousands of loops": MAIN + fill("for(;a;)\n"),
    "a comment that never ends": MAIN + "/*" + fill("/* \n"),
    "thousands of comments": MAIN + fill("/*\n*/"),
    "open blocks": MAIN + fill("#ifdef GL_ES\n"),
    "nested loops": MAIN + fill("for(;"),
}


@pytest.mark.parametrize("name", PASTES)
def test_a_64_kb_paste_is_read_quickly_as_a_whole(name):
    paste = PASTES[name]

    def read():
        source = library.normalise_pasted(paste)["source"] or paste
        checks.lint(source, slider_names=[slider["name"] for slider in record.parse_sliders(source)])

    assert cost(read) < 3 * LIMIT_S


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node to run the Desktop half's module")
def test_the_desktop_lint_reads_the_same_pastes_quickly(tmp_path):
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(list(PASTES.values())), encoding="utf-8")
    proc = subprocess.run(["node", str(ROOT / "tests" / "lint_probe.mjs"), str(path)], capture_output=True, text=True,
                          timeout=170, env={"PATH": os.environ.get("PATH", ""), "TMPDIR": str(tmp_path)})
    assert proc.returncode == 0, proc.stderr[-2000:]
    answers = [json.loads(line) for line in proc.stdout.splitlines()]
    slow = {name: a["seconds"] for name, a in zip(PASTES, answers) if a["seconds"] >= 3 * LIMIT_S}
    assert not slow, slow
    assert [a["findings"] for a in answers] == [[[f.rule, f.line] for f in checks.lint(s)] for s in PASTES.values()]
