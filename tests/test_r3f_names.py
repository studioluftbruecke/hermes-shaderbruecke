"""The exported React component loads and takes its props whatever the shader and its sliders are called.

Slider names and the shader's title are the user's words. A dot shader with a `size` slider or a
shader titled "Canvas" must not collide with a name the component itself uses.
"""

import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from shaderbruecke import checks, record  # noqa: E402
from shaderbruecke.exporters import r3f  # noqa: E402
from shaderbruecke.exporters.header import pascal  # noqa: E402

TITLES = ["dots", "canvas", "THREE", "three elements", "use memo", "fiber", "props", "react", "create material"]


def typescript() -> str | None:
    """The TypeScript package of the Hermes install the tests run against."""
    spec = importlib.util.find_spec("hermes_cli")
    for folder in spec.submodule_search_locations if spec and spec.submodule_search_locations else []:
        package = pathlib.Path(folder).parent / "node_modules" / "typescript"
        if package.is_dir():
            return str(package)
    return None


def shader(name="dots", slider="radius"):
    source = (f"// @slider {slider} 0.1..1.0 = 0.5 step 0.01\n"
              f"void mainImage(out vec4 fragColor, in vec2 fragCoord) {{ fragColor = vec4({slider}); }}\n")
    return {"id": "x", "version": 1, "name": name, "source": source, "tuned_values": {},
            "sliders": record.parse_sliders(source)}


@pytest.mark.skipif(shutil.which("node") is None or typescript() is None,
                    reason="needs node and the TypeScript package of a Hermes install")
def test_no_slider_or_title_collides_with_the_component(tmp_path):
    # Every word the component is written with, tried as a slider wherever a slider may have that name.
    words = set(re.findall(r"[A-Za-z_]\w*", r3f.component(shader())))
    docs = [shader(slider=word) for word in sorted(words)] + [shader(name=title) for title in TITLES]
    docs = [doc for doc in docs if doc["sliders"]
            and not [f for f in checks.lint(doc["source"]) if f.severity == "error"]]
    assert {"size", "material", "state", "props"} <= {doc["sliders"][0]["name"] for doc in docs}
    jobs = [{"component": pascal(doc["name"]), "slider": doc["sliders"][0]["name"], "files": r3f.files(doc, {})}
            for doc in docs]
    (tmp_path / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
    proc = subprocess.run(["node", str(ROOT / "tests" / "tsx_probe.mjs"), typescript(), str(tmp_path / "jobs.json")],
                          capture_output=True, text=True, timeout=120, env={"PATH": os.environ.get("PATH", "")})
    assert proc.returncode == 0, proc.stderr[-2000:]
    answers = [json.loads(line) for line in proc.stdout.splitlines()]
    assert len(answers) == len(jobs) > len(TITLES)
    broken = [a for a in answers if (a.get("byDefault"), a.get("set"), a.get("canvas")) != (0.5, 0.9, "fiber canvas")]
    assert not broken, broken
