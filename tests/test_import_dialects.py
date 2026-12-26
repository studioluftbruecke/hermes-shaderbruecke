"""Pasted shaders: Shadertoy, glslCanvas and ISF are detected and normalised to the internal form
(`mainImage`, Shadertoy uniforms, `@slider` lines from ISF float inputs); multipass, textures and
audio are refused with the reason."""

import pathlib
import sys
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))
sys.path.insert(0, str(ROOT / "tests"))

from shaderbruecke import checks, library, record  # noqa: E402

SHADERTOY = """void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 uv = fragCoord / iResolution.xy;
    fragColor = vec4(uv, 0.5 + 0.5 * sin(iTime), 1.0);
}
"""

GLSLCANVAS = """#ifdef GL_ES
precision mediump float;
#endif
uniform vec2 u_resolution;
uniform float u_time;
uniform vec2 u_mouse;

void main() {
    vec2 st = gl_FragCoord.xy / u_resolution;
    gl_FragColor = vec4(st.x, st.y, abs(sin(u_time)), 1.0);
}
"""

ISF = """/*{
    "DESCRIPTION": "Soft rings",
    "CREDIT": "by demo",
    "ISFVSN": "2.0",
    "CATEGORIES": ["Generator"],
    "INPUTS": [
        {"NAME": "rings", "TYPE": "float", "DEFAULT": 6.0, "MIN": 1.0, "MAX": 20.0, "LABEL": "Rings"},
        {"NAME": "invert", "TYPE": "bool", "DEFAULT": false},
        {"NAME": "tint", "TYPE": "color", "DEFAULT": [1.0, 0.5, 0.2, 1.0]}
    ]
}*/
void main() {
    vec2 p = isf_FragNormCoord - 0.5;
    p.x *= RENDERSIZE.x / RENDERSIZE.y;
    float v = 0.5 + 0.5 * sin(length(p) * rings * 6.2831 - TIME);
    if (invert) v = 1.0 - v;
    gl_FragColor = vec4(v * tint.rgb, 1.0);
}
"""


@pytest.mark.parametrize("source, dialect", [(SHADERTOY, "shadertoy"), (GLSLCANVAS, "glslcanvas"),
                                             (ISF, "isf"), ("float x;", "unknown")])
def test_dialects_are_detected(source, dialect):
    assert library.detect_dialect(source) == dialect


def lint_errors(source):
    sliders = record.parse_sliders(source)
    return [f for f in checks.lint(source, slider_names=[s["name"] for s in sliders]) if f.severity == "error"]


def test_shadertoy_passes_through_and_lints_clean():
    normal = library.normalise_pasted(SHADERTOY)
    assert normal["refused"] is None and normal["source"].strip() == SHADERTOY.strip()
    assert lint_errors(normal["source"]) == []


def test_glslcanvas_becomes_main_image_with_shadertoy_uniforms():
    normal = library.normalise_pasted(GLSLCANVAS)
    body = normal["source"]
    assert normal["refused"] is None
    assert "void mainImage(out vec4 fragColor, in vec2 fragCoord)" in body
    assert "u_time" not in body and "iTime" in body and "iResolution.xy" in body
    assert "gl_FragColor" not in body and "fragCoord / iResolution.xy" in body
    assert "precision" not in body and "#ifdef" not in body
    assert lint_errors(body) == []


def test_isf_float_inputs_become_sliders_and_the_rest_constants():
    normal = library.normalise_pasted(ISF)
    body = normal["source"]
    assert normal["refused"] is None and normal["name"] == "Soft rings" and normal["author"] == "by demo"
    assert record.parse_sliders(body) == [{"name": "rings", "min": 1.0, "max": 20.0, "default": 6.0,
                                           "step": None, "label": "Rings"}]
    assert "const bool invert = false;" in body and "const vec4 tint = vec4(1, 0.5, 0.2, 1);" in body
    assert "isf_FragNormCoord" not in body and "(fragCoord / iResolution.xy)" in body
    assert "TIME" not in body.replace("iTime", "") and "gl_FragColor" not in body
    assert len(normal["warnings"]) == 2
    assert lint_errors(body) == []


@pytest.mark.parametrize("source, reason", [
    (SHADERTOY.replace("vec4(uv,", "texture(iChannel0, uv) + vec4(uv,"), "iChannel"),
    (ISF.replace('"INPUTS"', '"PASSES": [{"TARGET": "a"}], "INPUTS"'), "multipass"),
    (ISF.replace('"TYPE": "bool"', '"TYPE": "image"'), "image and audio inputs"),
    (ISF.replace("float v =", "vec4 c = IMG_NORM_PIXEL(inputImage, isf_FragNormCoord);\n    float v ="), "samples images"),
    (GLSLCANVAS.replace("uniform vec2 u_mouse;", "uniform sampler2D u_tex;"), "textures"),
    (GLSLCANVAS.replace("uniform vec2 u_mouse;", "uniform float u_speed;"), "u_speed"),
    ("float nothing;", "not a Shadertoy"),
])
def test_unsupported_shaders_are_refused_with_the_reason(source, reason):
    normal = library.normalise_pasted(source)
    assert normal["source"] is None and reason in normal["refused"]


@pytest.mark.parametrize("header, reason", [
    ('{"ISFVSN": "2", "INPUTS": [{"NAME": "amt", "TYPE": "float", "MIN": "low"}]}', "amt"),
    ('{"ISFVSN": "2", "INPUTS": [{"NAME": "tint", "TYPE": "color", "DEFAULT": "red"}]}', "tint"),
    ('{"ISFVSN": "2", "INPUTS": [{"NAME": "spot", "TYPE": "point2D", "DEFAULT": [null, 1]}]}', "spot"),
    ('{"ISFVSN": "2", "INPUTS": [{"NAME": "n", "TYPE": "long", "DEFAULT": "many"}]}', "n"),
    ('{"ISFVSN": "2", "INPUTS": 5}', "INPUTS"),
])
def test_a_malformed_isf_header_is_refused_not_raised(header, reason):
    normal = library.normalise_pasted(f"/*{header}*/\nvoid main() {{ gl_FragColor = vec4(TIME); }}\n")
    assert normal["source"] is None and normal["refused"] and reason in normal["refused"]


def test_an_isf_label_cannot_add_lines_to_the_source():
    header = '{"ISFVSN": "2", "INPUTS": [{"NAME": "amt", "TYPE": "float", "LABEL": "x\\nfloat evil = 1.0;"}]}'
    body = library.normalise_pasted(f"/*{header}*/\nvoid main() {{ gl_FragColor = vec4(amt); }}\n")["source"]
    assert "\nfloat evil" not in body
    assert record.parse_sliders(body)[0]["name"] == "amt"


# conditionals and the GL_ES preamble -------------------------------------------------------------

ANTIALIASED = """#define AA 2
#define STEPS 64

float map(vec3 p) { return length(p) - 1.0; }

void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec3 tot = vec3(0.0);
#if AA > 1
    for (int m = 0; m < AA; m++)
#endif
    {
        float t = 0.0;
        #ifdef SOFT
          #if AA > 2
        t = 0.5;
          #else
        t = 0.25;
          #endif
        #endif // SOFT
        for (int i = 0; i < STEPS; i++) { t += map(vec3(0.0, 0.0, t)); }
        tot += vec3(t);
    }
    fragColor = vec4(tot, 1.0);
}
"""
PREAMBLES = ["#ifdef GL_ES\nprecision mediump float;\n#endif\n",
             "#ifdef GL_ES\r\n  precision highp float; // for phones\r\n#endif // GL_ES\r\n",
             "#ifdef GL_ES\n# ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n# else\n"
             "precision mediump float;\n# endif\nprecision highp int;\n#endif\n",
             "#version 300 es\nprecision highp float;\n"]


def test_a_shadertoy_paste_with_conditionals_arrives_byte_for_byte():
    assert library.normalise_pasted(ANTIALIASED)["source"] == ANTIALIASED
    assert lint_errors(ANTIALIASED) == []


@pytest.mark.parametrize("preamble", PREAMBLES)
def test_only_the_precision_preamble_is_removed(preamble):
    assert library.normalise_pasted(preamble + ANTIALIASED)["source"] == ANTIALIASED
    middle = ANTIALIASED.replace("\nfloat map", "\n" + preamble + "float map")
    assert library.normalise_pasted(middle)["source"] == ANTIALIASED


def test_a_gl_es_block_that_holds_more_keeps_it():
    block = "#ifdef GL_ES\nprecision highp float;\n#define SOFT\n#else\n#define HARD\n#endif\n"
    assert library.normalise_pasted(block + ANTIALIASED)["source"] == \
        block.replace("precision highp float;\n", "") + ANTIALIASED


def test_directives_in_a_comment_are_text():
    source = "/*\n#ifdef GL_ES\nprecision mediump float;\n#endif\n*/\n" + ANTIALIASED
    assert library.normalise_pasted(source)["source"] == source


@pytest.mark.parametrize("removed, kept", [
    ("precision highp float; /* Author: X\n * Licence: MIT */\n", "/* Author: X\n * Licence: MIT */\n"),
    ("#ifdef GL_ES\nprecision mediump float;\n#endif /* note\n goes on */\n", "/* note\n goes on */\n"),
    ("/* Author: X\n */ precision highp float;\n", "/* Author: X\n */\n"),
    ("/* a\n */ #ifdef GL_ES /* b\n */ precision highp float; /* c\n */ #endif /* d\n */\n", "/* a\n */ /* d\n */\n"),
    ("/* a\n */ precision highp float; /* b */ /* c\n */\n", "/* a\n */ /* c\n */\n"),
    ("precision highp float; // a /* that opens nothing\n", ""),
    ("precision highp float; /* never closed", "/* never closed"),
])
def test_a_comment_that_reaches_over_a_removed_line_stays_whole(removed, kept):
    after = "" if "never" in removed else ANTIALIASED
    before = ANTIALIASED if "never" in removed else ""
    assert library.normalise_pasted(before + removed + after)["source"] == before + kept + after


def test_glslcanvas_and_isf_keep_their_conditionals():
    inner = "#define SOFT\n#ifdef SOFT\nfloat edge() { return 0.5; }\n#else\nfloat edge() { return 0.0; }\n#endif\n"
    canvas = library.normalise_pasted(GLSLCANVAS.replace("void main()", inner + "void main()"))["source"]
    isf = library.normalise_pasted(ISF.replace("void main()", inner + "void main()"))["source"]
    for body in (canvas, isf):
        assert inner + "void mainImage(" in body
    assert "GL_ES" not in canvas and "precision" not in canvas


@pytest.mark.parametrize("paste", [
    SHADERTOY + "\n" * 64000 + "x",
    SHADERTOY + " " * 64000 + "x",
    SHADERTOY + "#ifdef GL_ES\n" * 4900,
    SHADERTOY + "#ifdef GL_ES\n" * 3200 + "#endif\n" * 3200,
    SHADERTOY + "for(" * 16000,
    SHADERTOY + "for(" * 12000 + ")" * 12000,
    SHADERTOY + "for(;" * 10000 + ")" * 10000,
    GLSLCANVAS + "\n" * 64000 + "x",
    ISF + "\n" * 64000 + "x",
], ids=["blank lines", "spaces", "open blocks", "nested blocks", "open loops", "nested loops", "nested headers",
        "glslCanvas", "ISF"])
def test_a_64_kb_paste_does_not_hold_the_server_up(paste):
    started = time.process_time()
    lint_errors(library.normalise_pasted(paste)["source"])
    assert time.process_time() - started < 2.0


def test_a_pasted_raymarcher_with_conditionals_lands(tmp_path, monkeypatch):
    import sb_fakes

    sb_fakes.fresh_profile(tmp_path, monkeypatch)
    answer = sb_fakes.call(sb_fakes.PLUGIN.shader_library, {"action": "import", "source": PREAMBLES[0] + ANTIALIASED})
    assert answer["success"] is True, answer
    shader = sb_fakes.call(sb_fakes.PLUGIN.shader_library, {"action": "get", "id": answer["id"]})["shader"]
    assert shader["source"] == ANTIALIASED


@pytest.mark.chromium
def test_a_pasted_raymarcher_with_conditionals_compiles(tmp_path):
    from shaderbruecke import renderer

    source = library.normalise_pasted(PREAMBLES[0] + ANTIALIASED)["source"]
    bundle = renderer.render_bundle(source, tmp_path)
    assert bundle.status == "ok", (bundle.status, bundle.compile_log, bundle.detail)
