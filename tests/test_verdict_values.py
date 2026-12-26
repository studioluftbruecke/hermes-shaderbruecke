"""A flash verdict belongs to the slider values it was measured with, through the routes Desktop asks.

The shader here is quiet at its default speed and strobes at the saved one. Whatever path the saved
value takes, the shader must not play by itself on the verdict of the quiet value.
"""

import pathlib
import sqlite3
import sys
import time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sb_fakes  # noqa: E402

SOURCE = ('// @slider speed 0.0..12.0 = 0.3 step 0.1 "Speed"\n'
          "void mainImage(out vec4 fragColor, in vec2 fragCoord) {\n"
          "  fragColor = vec4(vec3(0.5 + 0.5 * sin(iTime * 6.28 * speed)), 1.0);\n}\n")
FAST = 8.0


class Browser(sb_fakes.FakeBundle):
    """Reads a strobe when `speed` is above 4. `fail` stops it; `during` runs once inside a render."""

    def __init__(self, package):
        super().__init__()
        self.package, self.fail, self.during, self.speeds = package, False, None, []

    def __call__(self, source, out_dir, **kwargs):
        values = {slider["name"]: slider["default"] for slider in kwargs.get("sliders") or []}
        values.update(kwargs.get("values") or {})
        self.speeds.append(values["speed"])
        if self.during:
            hook, self.during = self.during, None
            hook()
        if self.fail:
            return self.package.renderer.BundleResult("no_browser", detail="no Chromium found")
        seen = super().__call__(source, out_dir, **kwargs)
        bundle = self.package.renderer.BundleResult("ok", frames=seen.frames, late=seen.late,
                                                    contact_sheet=seen.contact_sheet, thumb=seen.thumb, flash=seen.flash)
        if values["speed"] > 4:
            bundle.flash["lumas"] = [0.2 if i // 8 % 2 else 0.6 for i in range(len(bundle.flash["lumas"]))]
        return bundle


@pytest.fixture
def desk(tmp_path, monkeypatch):
    """The routes over an empty library, and the browser behind them."""
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from shaderbruecke.dashboard import plugin_api

    package = sys.modules[plugin_api._PACKAGE]          # the copy of the plugin the routes run
    base = tmp_path / "data"
    base.mkdir()
    path = base / "data.db"
    browser = Browser(package)
    monkeypatch.setattr(package.renderer, "render_bundle", browser)
    monkeypatch.setattr(package.settings_mod, "read_settings", lambda: dict(sb_fakes.SETTINGS))
    monkeypatch.setattr(plugin_api, "_storage", lambda: (sqlite3.connect(path, check_same_thread=False), base))
    monkeypatch.setattr(plugin_api, "_connect", lambda: sqlite3.connect(path))
    app = fastapi.FastAPI()
    app.include_router(plugin_api.router, prefix="/api")
    return Desk(TestClient(app), browser)


class Desk:
    def __init__(self, client, browser):
        self.client, self.browser = client, browser

    def post(self, path, **body):
        answer = self.client.post(f"/api{path}", json=body)
        assert answer.status_code == 200, answer.text
        return answer.json()

    def get(self, path):
        return self.client.get(f"/api{path}").json()

    def new(self):
        row = self.post("/import", source=SOURCE, name="pulse")["row"]
        assert row["autoplay"] is True and row["flash"] == "none", "quiet at its default"
        return row["id"]

    def save(self, shader_id, speed, version=None):
        self.post(f"/shaders/{shader_id}/slider_values" + (f"?version={version}" if version else ""),
                  values={"speed": speed})

    def idle(self):
        """Wait until no background job is left."""
        for _ in range(400):
            if not self.get("/library")["jobs"]:
                return
            time.sleep(0.02)
        raise AssertionError("a job did not end")

    def plays(self, shader_id, version=1):
        """Whether each place that can start the shader may: they must all say the same."""
        row = next(r for r in self.get("/library")["rows"] if r["id"] == shader_id)
        detail = self.get(f"/shaders/{shader_id}")
        says = {"version": self.get(f"/shaders/{shader_id}/versions/{version}")["autoplay"],
                "card": self.get(f"/shaders/{shader_id}/targets?version={version}")["autoplay"]}
        if row["version"] == version:
            says |= {"grid": row["autoplay"], "sheet": detail["latest"]["autoplay"], "detail row": detail["row"]["autoplay"]}
        assert len(set(says.values())) == 1, says
        return says["card"]


def test_an_imported_share_file_is_checked_with_its_saved_values(desk):
    share = desk.get(f"/shaders/{desk.new()}/share")["share"]
    fast = desk.post("/import", share={**share, "tuned_values": {"speed": FAST}})
    assert desk.browser.speeds[-1] == FAST
    assert fast["row"]["flash"] == "block" and not desk.plays(fast["row"]["id"])
    assert any("flash" in warning for warning in fast["warnings"]), fast["warnings"]
    slow = desk.post("/import", share={**share, "tuned_values": {"speed": 0.5}})["row"]
    assert desk.plays(slow["id"]) and desk.get(f"/shaders/{slow['id']}")["latest"]["tunedValues"] == {"speed": 0.5}


def test_a_value_saved_while_the_browser_cannot_run_waits_for_a_check(desk):
    shader_id = desk.new()
    desk.browser.fail = True
    desk.save(shader_id, FAST)
    desk.idle()
    assert not desk.plays(shader_id)
    assert desk.get("/library")["rows"][0]["states"] == ["legacy"], "it reads as not flash-checked"
    desk.browser.fail = False
    desk.post("/jobs/thumbs")
    desk.idle()
    assert desk.get("/library")["rows"][0]["flash"] == "block" and not desk.plays(shader_id)
    desk.save(shader_id, 0.5)
    desk.idle()
    assert desk.plays(shader_id), "a saved quiet value plays again after its check"


def test_a_reset_after_an_unchecked_value_goes_back_to_the_checked_one(desk):
    shader_id = desk.new()
    desk.browser.fail = True
    desk.save(shader_id, FAST)
    desk.idle()
    assert desk.client.delete(f"/api/shaders/{shader_id}/slider_values").status_code == 200
    desk.idle()
    assert desk.plays(shader_id)


def test_a_fork_of_a_version_with_an_unchecked_value_waits_too(desk):
    shader_id = desk.new()
    checked = desk.post(f"/shaders/{shader_id}/fork", version=1)["row"]
    assert desk.plays(checked["id"])
    desk.browser.fail = True
    desk.save(shader_id, FAST)
    desk.idle()
    forked = desk.post(f"/shaders/{shader_id}/fork", version=1)["row"]
    assert not desk.plays(forked["id"])


def test_a_value_saved_during_check_now_wins_over_the_older_check(desk):
    shader_id = desk.new()
    desk.browser.fail = True
    desk.save(shader_id, 1.0)                       # a quiet value without a check, for Check now to find
    desk.idle()
    desk.browser.fail = False

    def save_and_check():
        desk.save(shader_id, FAST)
        while desk.get("/library")["rows"][0]["flash"] != "block":
            time.sleep(0.02)

    desk.browser.during = save_and_check
    job = desk.post("/jobs/thumbs")["job"]
    desk.idle()
    assert desk.browser.speeds[-2:] == [1.0, FAST]
    assert desk.get("/library")["rows"][0]["flash"] == "block" and not desk.plays(shader_id)
    assert desk.get(f"/jobs/{job['id']}")["job"]["state"] == "done"


def test_a_value_saved_on_an_older_version_waits_until_check_now(desk):
    shader_id = desk.new()
    saved = desk.post(f"/shaders/{shader_id}/versions", source=SOURCE + "// v2\n", base_version=1)
    assert saved["ok"], saved
    desk.save(shader_id, FAST, version=1)
    desk.idle()
    assert not desk.plays(shader_id, version=1) and desk.plays(shader_id, version=2)
    desk.post("/jobs/thumbs")
    desk.idle()
    assert desk.get(f"/shaders/{shader_id}/versions/1")["checks"]["flash"] == "block"


def test_the_library_checks_the_newest_version_of_each_shader_first(desk):
    ids = [desk.new(), desk.new()]
    for shader_id in ids:
        desk.post(f"/shaders/{shader_id}/versions", source=SOURCE + "// v2\n", base_version=1)
    desk.browser.fail = True
    for shader_id in ids:
        desk.save(shader_id, 1.0, version=1)
        desk.save(shader_id, 2.0, version=2)
    desk.idle()
    desk.browser.fail, desk.browser.speeds[:] = False, []
    job = desk.post("/jobs/thumbs")["job"]
    desk.idle()
    assert job["total"] == 4 and desk.browser.speeds == [2.0, 2.0, 1.0, 1.0]
