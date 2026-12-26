"""The flash check on real frames: strobes of any shape are held, and only a verdict of the current
check lets a stored shader play by itself."""

import json
import pathlib
import sqlite3
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import sb_fakes  # noqa: E402
from sb_fakes import PLUGIN, call  # noqa: E402
from shaderbruecke import checks, library, record, renderer  # noqa: E402

BODY = "void mainImage(out vec4 fragColor, in vec2 fragCoord) {{ fragColor = vec4(vec3({}), 1.0); }}\n"
UV = "fragCoord.x / iResolution.x"


@pytest.mark.chromium
@pytest.mark.parametrize("value, verdict", [
    (f"{UV} * (0.75 + 0.25 * sin(iTime * 31.4159))", "block"),       # 5 Hz sine
    (f"{UV} * (0.7 + 0.3 * sin(iTime * 188.4956))", "block"),        # 30 Hz, zero at every 1/60 s
    (f"{UV} * abs(fract(iTime * 4.0) * 2.0 - 1.0)", "block"),        # 4 Hz triangle
    (f"{UV} * step(0.5, fract(iTime * 8.0))", "block"),              # 8 Hz hard strobe
    (f"{UV} * (0.5 + 0.5 * sin(iTime * 6.2832))", "none"),           # 1 Hz pulse
    # Short flashes at rates that divide 60 and 120, over a visible background.
    ("(0.4 + 0.6 * fragCoord.x / iResolution.x) * step(0.88, fract(iTime * 20.0))", "block"),
    ("(0.4 + 0.6 * fragCoord.x / iResolution.x) * step(0.80, fract(iTime * 30.0))", "block"),
    ("(0.4 + 0.6 * fragCoord.x / iResolution.x) * step(0.85, fract(iTime * 24.0))", "block"),
    ("(0.4 + 0.6 * fragCoord.x / iResolution.x) * step(0.90, fract(iTime * 15.0))", "block"),
    (f"{UV} * (0.6 + 0.4 * step(0.5, fract(iTime * 127.0)))", "block"),   # on a 60 Hz screen: 7 Hz
    (f"{UV} * (0.6 + 0.4 * step(0.5, fract(iTime * 1.0)))", "none"),
])
def test_the_scan_reads_the_strobe_a_viewer_sees(tmp_path, value, verdict):
    bundle = renderer.render_bundle(BODY.format(value), tmp_path)
    assert bundle.status == "ok", bundle.detail
    seen = checks.flash_report(bundle.flash)
    assert seen["verdict"] == verdict, seen


# stored verdicts --------------------------------------------------------------------------------

OLD_PASS = {"verdict": "none", "max_general_per_s": 0, "red": False, "pairs": 0, "frames": 61}
STEADY = [0.3] * renderer.FLASH_FRAMES
STROBE = [0.2 if i // 12 % 2 else 0.6 for i in range(renderer.FLASH_FRAMES)]       # 5 Hz


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """A library whose one shader passed the check of an earlier plugin version."""
    db, base = sb_fakes.fresh_profile(tmp_path, monkeypatch)
    shader_id = sb_fakes.new_shader(db, base)
    conn = sqlite3.connect(db)
    record.rewrite(conn, base, shader_id, 1, lambda doc: doc["checks"].update(flash=dict(OLD_PASS)))
    yield conn, base, shader_id
    conn.close()


def scan_reads(monkeypatch, lumas, status="ok"):
    """The browser of the re-check, faked: it reads these luminances."""
    runs = []

    def render_thumb(source, out_dir, **kwargs):
        runs.append(kwargs)
        if status != "ok":
            return renderer.BundleResult(status, detail="no Chromium found")
        path = pathlib.Path(out_dir) / renderer.THUMB_NAME
        path.write_bytes(b"RIFF fake")
        return renderer.BundleResult("ok", thumb=str(path),
                                     flash=sb_fakes.scan_of(lumas, kwargs["sliders"], kwargs["values"]))

    monkeypatch.setattr(renderer, "render_thumb", render_thumb)
    return runs


def test_a_pass_of_the_earlier_check_never_plays_by_itself(lib):
    conn, _base, shader_id = lib
    doc = record.latest(conn, shader_id)
    assert library.autoplay(doc) is False and library.states(doc, has_thumb=True) == ["legacy"]
    fresh = {**doc, "checks": {**doc["checks"], "flash": sb_fakes.flash_none(sb_fakes.SKY)}}
    assert library.autoplay(fresh) is True and library.states(fresh, has_thumb=True) == []


@pytest.mark.parametrize("again", ["play", "render the same source"])
def test_playing_an_older_shader_checks_it_again_first(lib, monkeypatch, again):
    conn, _base, shader_id = lib
    runs = scan_reads(monkeypatch, STEADY)

    def ask():
        return call(PLUGIN.shader_library, {"action": "play", "id": shader_id}) if again == "play" else \
            call(PLUGIN.shader_render, {"id": shader_id, "source": sb_fakes.SKY})

    answer = ask()
    assert "media" in answer, answer
    assert answer["checks"]["flash"]["method"] == checks.FLASH_METHOD
    assert library.autoplay(record.latest(conn, shader_id))
    ask()
    assert len(runs) == 1, "a version the current check passed is not checked again"


def test_an_older_shader_that_strobes_is_held_and_stays_flagged(lib, monkeypatch):
    conn, _base, shader_id = lib
    scan_reads(monkeypatch, STROBE)
    answer = call(PLUGIN.shader_library, {"action": "play", "id": shader_id})
    assert "media" not in answer and "block" in answer["warning"], answer
    assert library.states(record.latest(conn, shader_id), has_thumb=True) == ["flash_block"]


def test_an_older_shader_that_cannot_be_checked_is_held_with_the_reason(lib, monkeypatch):
    conn, _base, shader_id = lib
    scan_reads(monkeypatch, [], status="no_browser")
    answer = call(PLUGIN.shader_library, {"action": "play", "id": shader_id})
    assert "media" not in answer and "current flash check" in answer["warning"], answer
    assert record.latest(conn, shader_id)["checks"]["flash"] == OLD_PASS


def test_the_preview_job_checks_every_older_shader_again(lib, monkeypatch):
    from shaderbruecke import thumbs

    conn, base, shader_id = lib
    runs = scan_reads(monkeypatch, STROBE)
    record.set_slider_values(conn, base, shader_id, {"sunHeight": 0.9})
    assert thumbs.missing(conn) == [{"id": shader_id, "version": 1}]
    job = thumbs.start_backfill(conn, base, lambda: PLUGIN._storage()[0], background=False)
    assert job["state"] == "done" and job["errors"] == [] and thumbs.missing(conn) == []
    doc = record.latest(conn, shader_id)
    assert library.flash_verdict(doc) == "block" and doc["tuned_values"] == {"sunHeight": 0.9}
    assert runs[0]["values"] == {"sunHeight": 0.9}
