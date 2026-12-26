"""Pure checks for a Shadertoy-style shader: lint, frame statistics, flash verdict.

Nothing here starts a browser or imports Hermes, so the tests run on any host and the same
algorithms can be mirrored in `desktop/plugin.js`.

The lint reads its rules from `lint_rules.json`, one table shared with the Desktop half. Two rule
kinds exist because a negative condition cannot be one regular expression:

``regex``
    A pattern applied to the source with comments blanked out (comments keep their newlines, so
    line numbers stay the ones the agent wrote). A `while (true)` inside a comment must never
    block a render: the skill asks for heavily commented shaders.
``for_bound``
    A small parse: every ``for`` statement's middle clause must compare the counter against a
    literal, a ``const`` or a ``#define`` of a number in the same source, so the driver can bound the loop.
"""

from __future__ import annotations

import bisect
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

RULES_PATH = Path(__file__).with_name("lint_rules.json")

_FLASH_STEP = 0.10          # WCAG 2.3.1: a flash is a pair of opposing changes of >= 10% luminance
_FLASH_DARK = 0.80          # ... where the darker of the two states is below 80% relative luminance
_RED_STEP = 0.20            # saturated-red share change that counts as a red flash
_WINDOW = 1.0               # seconds
_WINDOW_SLACK = 0.02        # seconds, about two frames of the scan
_MAX_SWINGS = 6             # three flashes of two opposing changes each, allowed in one window
# Raised when the check starts to catch strobes it used to pass: a stored `none` of an older method
# no longer lets a shader play by itself (`library.flash_verdict`).
FLASH_METHOD = 2


@dataclass(frozen=True)
class LintFinding:
    rule: str
    line: int
    severity: str           # "error" | "warn"
    message: str
    hint: str = ""

    def as_dict(self) -> dict:
        return {"rule": self.rule, "line": self.line, "severity": self.severity,
                "message": self.message, "hint": self.hint}


def load_rules(path: Path | str | None = None) -> list[dict]:
    data = json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))
    rules = data["rules"] if isinstance(data, dict) else data
    return [dict(rule) for rule in rules]


# Read once, with the code. A gateway keeps these modules until a plugin reload, so a rules file
# read per call could come from newer files on disk and name a kind this code cannot run.
RULES = load_rules()


def strip_comments(source: str) -> str:
    """Blank out ``//`` and ``/* */`` comments with spaces, keeping every newline.

    Newlines survive so a finding's line number is the agent's line number.
    """
    out: list[str] = []
    i, n = 0, len(source)
    while i < n:
        char = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if char == "/" and nxt == "/":
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
        elif char == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (source[i] == "*" and i + 1 < n and source[i + 1] == "/"):
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            if i < n:
                out.append("  ")
                i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _for_bounds(text: str) -> list[tuple[int, int, int]]:
    """(index of ``for``, start and end of its second clause) for every ``for`` header with a ``;``.
    One pass over the parentheses, so nested or never closed headers cost no more than plain ones."""
    loops = {match.end() - 1: match.start() for match in re.finditer(r"\bfor\s*\(", text)}
    found: list[tuple[int, int, int]] = []
    pending: list[tuple[int, list[int]]] = []       # open parentheses, each with its own semicolons

    def close(start: int, marks: list[int], end: int) -> None:
        if start in loops and marks:
            found.append((loops[start], marks[0] + 1, marks[1] if len(marks) > 1 else end))

    for match in re.finditer(r"[();]", text):
        char, index = match.group(), match.start()
        if char == "(":
            pending.append((index, []))
        elif pending and char == ";":
            pending[-1][1].append(index)
        elif pending:
            close(*pending.pop(), index)
    for start, marks in pending:
        close(start, marks, len(text))
    return found


_DEFINE_RE = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)[ \t]+(.*)$", re.M)
_NUMBER_RE = re.compile(r"\(?[ \t]*(?:0[xX][0-9a-fA-F]+|[0-9]+(?:\.[0-9]*)?)[uUfF]?[ \t\r]*(?:\)[ \t\r]*)?")


def _const_names(text: str) -> set[str]:
    """Names a loop may count to: a `const`, or a `#define` that is a number wherever it is defined."""
    names, others = set(re.findall(r"\bconst\s+\w+\s+([A-Za-z_]\w*)\s*=", text)), set()
    for name, value in _DEFINE_RE.findall(text):
        (names if _NUMBER_RE.fullmatch(value) else others).add(name)
    return names - others


_BOUND_RE = re.compile(r"\s*[A-Za-z_]\w*\s*(<=|>=|<|>)\s*([0-9]+(?:\.[0-9]*)?|[A-Za-z_]\w*)\s*")

# The names `@slider` lines claim. record.parse_sliders is stricter (range, default, cap); the
# renderer passes its parsed names, and this loose read is for callers with only the source.
_SLIDER_NAME_RE = re.compile(r"^[ \t]*//[ \t]*@slider[ \t]+([A-Za-z_]\w*)", re.M)
_DECL_TYPE = r"(?:float|int|uint|bool|[biu]?vec[234]|mat[234](?:x[234])?)"


def slider_names_in(source: str) -> list[str]:
    return list(dict.fromkeys(_SLIDER_NAME_RE.findall(source)))


def _slider_declarations(text: str, names: Iterable[str]) -> list[tuple[str, int, str]]:
    """(name, index, scope) for each declaration of a slider name. Parameters are skipped: a
    parameter named like a slider and called with it is fine. `#define` counts as global."""
    found = []
    for name in names:
        pattern = re.compile(rf"(?:\b{_DECL_TYPE}[ \t]+|#[ \t]*define[ \t]+){re.escape(name)}\b")
        read = round_depth = curly_depth = 0
        for match in pattern.finditer(text):
            round_depth += text.count("(", read, match.start()) - text.count(")", read, match.start())
            curly_depth += text.count("{", read, match.start()) - text.count("}", read, match.start())
            read = match.start()
            if round_depth > 0:
                continue
            nested = curly_depth > 0
            global_scope = match.group(0).lstrip().startswith("#") or not nested
            found.append((name, match.start(), "global" if global_scope else "local"))
    return found


def lint(source: str, rules: Sequence[dict] | None = None,
         slider_names: Sequence[str] | None = None) -> list[LintFinding]:
    """Every finding for `source`, ordered by line. Comments are stripped first, always.

    `slider_names` are the sliders the renderer will declare as uniforms; by default the names on
    the source's `@slider` lines."""
    stripped = strip_comments(source)
    constants = _const_names(stripped)
    names = list(slider_names) if slider_names is not None else slider_names_in(source)
    findings: list[LintFinding] = []
    breaks = [match.start() for match in re.finditer(r"\n", stripped)]

    def line_at(index: int) -> int:
        return bisect.bisect_left(breaks, index) + 1

    for rule in rules if rules is not None else RULES:
        kind = rule.get("kind", "regex")
        severity = rule.get("severity", "error")
        if kind == "regex":
            pattern = re.compile(rule["pattern"])
            for match in pattern.finditer(stripped):
                findings.append(LintFinding(rule["id"], line_at(match.start()), severity,
                                            rule.get("message", rule["id"]), rule.get("hint", "")))
        elif kind == "for_bound":
            for index, start, end in _for_bounds(stripped):
                match = _BOUND_RE.fullmatch(stripped, start, end)
                bound = match.group(2) if match else None
                bounded = bool(match) and (bound[0].isdigit() or bound in constants)
                if not bounded:
                    findings.append(LintFinding(rule["id"], line_at(index), severity,
                                                rule.get("message", "unbounded loop"),
                                                rule.get("hint", "")))
        elif kind == "slider_decl":
            for name, index, scope in _slider_declarations(stripped, names):
                if scope == rule.get("scope", "global"):
                    findings.append(LintFinding(rule["id"], line_at(index), severity,
                                                rule.get("message", "").replace("{name}", name),
                                                rule.get("hint", "").replace("{name}", name)))
        else:
            raise ValueError(f"unknown lint rule kind: {kind}")
    return sorted(findings, key=lambda f: (f.line, f.rule))


def frame_stats(lumas: Iterable[float]) -> tuple[float, float]:
    """Mean and population standard deviation of a frame's luminances."""
    values = [float(v) for v in lumas]
    if not values:
        return 0.0, 0.0
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    return mean, variance ** 0.5


STILL_SHARE = 0.002        # under 0.2% of pixels changed between every pair of frames: still


def motion(frames: Sequence[dict], late: Sequence[dict] = ()) -> dict:
    """`moving`, `still` or `unknown` from each frame's `moved` share (changed pixels against the
    previous frame). `luma_mean` cannot answer this: drifting clouds keep it constant.

    `late` holds frames rendered only for this check ({t, moved} against the first frame). When the
    contact frames look alike but a late frame differs, the shader moves slowly: `moving` with
    `slow: true`, so a slow drift is not mistaken for a shader that ignores iTime."""
    moved = [frame["moved"] for frame in frames[1:] if isinstance(frame.get("moved"), (int, float))]
    late = [{"t": f["t"], "moved": f["moved"]} for f in late if isinstance(f.get("moved"), (int, float))]
    if not moved:
        return {"verdict": "unknown", "moved": [], "max": None, "late": late, "slow": False}
    peak = max(moved)
    slow = peak < STILL_SHARE and any(f["moved"] >= STILL_SHARE for f in late)
    verdict = "moving" if peak >= STILL_SHARE or slow else "still"
    return {"verdict": verdict, "moved": moved, "max": peak, "late": late, "slow": slow}


def flat(frames: Sequence[dict]) -> bool:
    """True when every frame is a single colour (`luma_std < 0.01`) or black (`mean < 0.02`)."""
    if not frames:
        return False
    for frame in frames:
        std = frame.get("luma_std")
        mean = frame.get("luma_mean")
        if std is None or mean is None:
            continue
        if std >= 0.01 and mean >= 0.02:
            return False
    return True


def _swings(values: Sequence[float], step: float, dark: float = math.inf) -> list[tuple[int, int]]:
    """(first frame, last frame) of every change of at least `step` between opposite extremes whose
    darker extreme is below `dark`, in order. A smooth change counts by its whole height, and a
    ripple smaller than `step` neither splits a swing nor adds one."""
    turns: list[int] = []            # the frames where the direction changes
    low = high = direction = 0       # frames of the darkest and brightest value since the last turn
    for i, value in enumerate(values):
        low = i if value <= values[low] else low
        high = i if value >= values[high] else high
        if direction >= 0 and values[high] - value >= step - 1e-9:
            turns.append(high)
            direction, low = -1, i
        elif direction <= 0 and value - values[low] >= step - 1e-9:
            turns.append(low)
            direction, high = 1, i
    if direction:
        turns.append(high if direction > 0 else low)
    return [(start, values.index(values[end], start)) for start, end in zip(turns, turns[1:])
            if min(values[start], values[end]) < dark]


def _busiest(swings: list[tuple[int, int]], times: Sequence[float], window: float) -> int:
    """The most swings in a row that begin and end inside `window` seconds."""
    first = most = 0
    for last, (_start, end) in enumerate(swings):
        while first <= last and times[end] - times[swings[first][0]] > window + 1e-9:
            first += 1
        most = max(most, last - first + 1)
    return most


def _short_flash(values: Sequence[float]) -> bool:
    """Whether a flash or a dark gap lasted a single frame. The scan can step over more like it, so
    its count is only a lower bound."""
    return any((b - a) * (b - c) > 0 and min(abs(b - a), abs(b - c)) >= _FLASH_STEP - 1e-9
               and min(max(a, c), b) < _FLASH_DARK
               for a, b, c in zip(values, values[1:], values[2:]))


def flash_report(scan: dict) -> dict:
    """The verdict of a renderer's scan (`BundleResult.flash`) as a version stores it, with the slider
    values the scan was drawn with: `library.flash_verdict` counts it only for those. Empty without a scan."""
    if not scan.get("lumas"):
        return {}
    return {**flash_verdict(scan["lumas"], scan["reds"], times=scan["times"]), "values": scan["values"]}


def flash_verdict(lumas: Sequence[float], red_shares: Sequence[float] | None = None,
                  times: Sequence[float] | None = None) -> dict:
    """The WCAG 2.3.1 general flash threshold on the frame's mean relative luminance, for frames at
    `times` in seconds (by default 60 a second).

    A flash is a pair of opposing changes of at least ``0.10`` where the darker of the two states
    is below ``0.80``; the shape of the change (a jump, a sine) does not matter. More than three
    flashes (six changes) in any one second is ``block``, exactly three is ``warn``, fewer is
    ``none``. A saturated-red share that jumps by ``0.20`` or more, or swings that far as often as
    three flashes per second, is a red flash and never returns ``none``. Neither does a ``short``
    flash, one that lasted a single frame.

    The numbers see only what the scan sampled (`renderer.flash_times`). A strobe that starts after
    the scan or whose parts cancel out in the frame's mean stays unseen, and so can flashes
    shorter than a frame of the scan (8 ms).
    """
    values = [float(v) for v in lumas]
    reds = [float(v) for v in red_shares or []]
    times = times or [i / 60 for i in range(len(values))]
    swings = _swings(values, _FLASH_STEP, _FLASH_DARK)
    busiest = _busiest(swings, times, _WINDOW)

    # The scan sees a turn up to a frame late, so for the warning a second is a little longer.
    near = _WINDOW + _WINDOW_SLACK
    # A red jump is judged between frames at least 1/60 s apart.
    red = _busiest(_swings(reds, _RED_STEP), times, near) >= _MAX_SWINGS or any(
        abs(reds[later] - reds[i]) >= _RED_STEP for i in range(len(reds))
        if (later := bisect.bisect_left(times, times[i] + 1 / 60 - 1e-9)) < len(reds))

    short = _short_flash(values)

    verdict = "block" if busiest > _MAX_SWINGS else \
        "warn" if red or short or _busiest(swings, times, near) >= _MAX_SWINGS else "none"
    return {"max_general_per_s": busiest / 2, "red": red, "short": short, "verdict": verdict,
            "pairs": len(swings) // 2, "frames": len(values), "method": FLASH_METHOD}
