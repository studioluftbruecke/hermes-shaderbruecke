"""Frame statistics and the flash verdict, on synthetic luminance sequences."""

import importlib.util
import math
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))

from shaderbruecke import renderer  # noqa: E402


def load_checks():
    spec = importlib.util.spec_from_file_location("shaderbruecke_checks", ROOT / "checks.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


CHECKS = load_checks()


def square_wave(fps: float, hz: float, frames: int = 61, low: float = 0.0, high: float = 1.0):
    period = fps / hz
    return [high if (i % period) < period / 2 else low for i in range(frames)]


def test_frame_stats_mean_and_std():
    mean, std = CHECKS.frame_stats([0.2, 0.2, 0.2])
    assert round(mean, 6) == 0.2
    assert round(std, 6) == 0.0
    mean, std = CHECKS.frame_stats([0.0, 1.0])
    assert round(mean, 6) == 0.5
    assert round(std, 6) == 0.5


def test_flat_detects_black_and_single_colour():
    black = [{"luma_mean": 0.0, "luma_std": 0.0}, {"luma_mean": 0.0, "luma_std": 0.0}]
    grey = [{"luma_mean": 0.5, "luma_std": 0.0}]
    textured = [{"luma_mean": 0.5, "luma_std": 0.2}]
    assert CHECKS.flat(black) is True
    assert CHECKS.flat(grey) is True
    assert CHECKS.flat(textured) is False
    assert CHECKS.flat(textured + black) is False


def test_two_hertz_flicker_is_none():
    verdict = CHECKS.flash_verdict(square_wave(60, 2))
    assert verdict["verdict"] == "none", verdict


def test_five_hertz_flicker_blocks():
    verdict = CHECKS.flash_verdict(square_wave(60, 5))
    assert verdict["verdict"] == "block", verdict


def test_exactly_three_flashes_warns():
    # Six opposing transitions inside one second: three completed flashes.
    frames = ([1.0] * 10 + [0.0] * 5 + [1.0] * 10 + [0.0] * 10 + [1.0] * 10 + [0.0] * 10 + [1.0] * 6)
    assert len(frames) == 61
    verdict = CHECKS.flash_verdict(frames)
    assert verdict["max_general_per_s"] == 3, verdict
    assert verdict["verdict"] == "warn", verdict


def test_slow_fade_is_not_a_flash():
    # One 0.5 s ramp each way is a single pair of changes.
    frames = [i / 50 for i in range(0, 25)] + [1 - i / 50 for i in range(0, 25)] + [0.0] * 10
    assert CHECKS.flash_verdict(frames)["verdict"] == "none"


def test_bright_states_do_not_count():
    # Changes between 0.85 and 1.0 are fast but the darker state is above 0.80: no general flash.
    frames = square_wave(60, 5, low=0.85, high=1.0)
    assert CHECKS.flash_verdict(frames)["verdict"] == "none"


def test_red_share_never_returns_none():
    lumas = [0.5] * 60
    reds = [0.0] * 30 + [0.6] * 30
    verdict = CHECKS.flash_verdict(lumas, reds)
    assert verdict["red"] is True
    assert verdict["verdict"] == "warn"


def test_empty_sequence_is_none():
    assert CHECKS.flash_verdict([])["verdict"] == "none"


# Wave shapes by phase (0..1), each between 0 and 1.
WAVES = {
    "sine": lambda p: 0.5 + 0.5 * math.sin(2 * math.pi * p),
    "triangle": lambda p: 1 - abs(2 * (p % 1.0) - 1),
    "sawtooth": lambda p: p % 1.0,
    "square": lambda p: 1.0 if p % 1.0 < 0.5 else 0.0,
}


def scan(shape, hz, *, phase=0.0, low=0.2, high=0.5):
    """The luminances the renderer's scan reads from a wave, or from a pulse that is on for that share
    of its period."""
    wave = WAVES[shape] if shape in WAVES else lambda p: 1.0 if p % 1.0 < shape else 0.0
    return [round(low + (high - low) * wave(hz * t + phase), 4) for t in renderer.flash_times()]


def verdict_of(lumas):
    return CHECKS.flash_verdict(lumas, [0.0] * len(lumas), times=renderer.flash_times())["verdict"]


@pytest.mark.parametrize("shape", WAVES)
@pytest.mark.parametrize("hz", [3.5, 4, 5, 6.4, 8, 10, 15, 24, 30])
def test_a_strobe_above_three_flashes_per_second_blocks_whatever_its_shape(shape, hz):
    phases = [k / 8 for k in range(8)]
    seen = {phase: verdict_of(scan(shape, hz, phase=phase)) for phase in phases}
    assert set(seen.values()) == {"block"}, seen


SHORT = [0.06, 0.09, 0.12, 0.2, 0.8, 0.88, 0.94]


@pytest.mark.parametrize("hz", [3.5, 4, 5, 6, 8, 10, 12, 15, 20, 24, 25, 29.97, 30])
def test_a_strobe_of_short_flashes_or_short_gaps_never_plays(hz):
    seen = {(share, k): verdict_of(scan(share, hz, phase=k / 24)) for share in SHORT for k in range(24)}
    assert "none" not in seen.values(), [key for key, verdict in seen.items() if verdict == "none"]


@pytest.mark.parametrize("hz", [59.94, 60, 63.5, 75, 119, 120, 127, 144, 240, 254, 381])
def test_a_strobe_faster_than_the_screen_never_plays(hz):
    # A 60 Hz screen shows 127 Hz as 7 flashes a second, so a rate in step with the scan must not hide.
    seen = {(shape, k): verdict_of(scan(shape, hz, phase=k / 24)) for shape in ("sine", 0.2, 0.5) for k in range(24)}
    assert "none" not in seen.values(), [key for key, verdict in seen.items() if verdict == "none"]


def test_no_strobe_of_flashes_or_gaps_of_8_ms_plays():
    # The README names this length: shorter ones can fall between two frames of the scan.
    seen = {(hz, share, k): verdict_of(scan(share, hz, phase=k / 24)) for hz in [3.5 + 0.5 * i for i in range(54)]
            for share in (0.008 * hz, 1 - 0.008 * hz) for k in range(24)}
    assert "none" not in seen.values(), [key for key, verdict in seen.items() if verdict == "none"]


def test_a_single_very_short_flash_waits_for_a_click():
    lumas = [0.2] * renderer.FLASH_FRAMES
    lumas[70] = 0.5
    seen = CHECKS.flash_verdict(lumas, times=renderer.flash_times())
    assert (seen["verdict"], seen["short"], seen["max_general_per_s"]) == ("warn", True, 1)
    lumas[71:75] = [0.5] * 4                                # a longer one is a normal cut
    assert CHECKS.flash_verdict(lumas, times=renderer.flash_times())["verdict"] == "none"


@pytest.mark.parametrize("shape", WAVES)
@pytest.mark.parametrize("hz", [0.1, 0.5, 1, 1.5, 2])
def test_slow_pulses_pass_even_between_black_and_white(shape, hz):
    phases = [k / 8 for k in range(8)]
    seen = {phase: verdict_of(scan(shape, hz, phase=phase, low=0.0, high=1.0)) for phase in phases}
    assert set(seen.values()) == {"none"}, seen


@pytest.mark.parametrize("shape", WAVES)
def test_three_flashes_per_second_is_the_warning_not_a_block(shape):
    phases = [k / 8 for k in range(8)]
    assert {verdict_of(scan(shape, 3, phase=phase)) for phase in phases} == {"warn"}


def test_a_shallow_or_bright_flicker_is_no_general_flash():
    assert verdict_of(scan("sine", 8, low=0.30, high=0.39)) == "none"    # under 10%
    assert verdict_of(scan("sine", 8, low=0.82, high=1.0)) == "none"     # the darker state is above 80%


def test_ripple_on_a_strobe_does_not_hide_it_and_ripple_on_a_slow_fade_does_not_make_one():
    ripple = [0.03 * math.sin(i * 1.9) for i in range(renderer.FLASH_FRAMES)]
    strobe = [a + b for a, b in zip(scan("sine", 5), ripple)]
    fade = [a + b for a, b in zip(scan("sine", 0.5, low=0.0, high=1.0), ripple)]
    assert (verdict_of(strobe), verdict_of(fade)) == ("block", "none")


def test_a_smooth_red_strobe_warns_and_slow_red_motion_does_not():
    dim = [0.1] * renderer.FLASH_FRAMES
    strobe = CHECKS.flash_verdict(dim, scan("sine", 5, low=0.0, high=0.6), times=renderer.flash_times())
    drift = CHECKS.flash_verdict(dim, scan("sine", 0.5, low=0.0, high=0.6), times=renderer.flash_times())
    assert (strobe["red"], strobe["verdict"]) == (True, "warn")
    assert (drift["red"], drift["verdict"]) == (False, "none")
