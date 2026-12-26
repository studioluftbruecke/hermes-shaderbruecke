"""Every regular expression that reads a pasted shader, and long texts made to slow each one down.

`python_patterns()` and `desktop_patterns()` read the patterns out of the code, so a new pattern is
covered without a line here. `attacks(pattern)` walks a pattern's own parse tree: for each part that
repeats, the shortest text that leads there, a long run of what the part accepts, and a character
that ends the match.
"""

from __future__ import annotations

import ast
import importlib
import json
import pathlib
import re
import re._constants as sre
import re._parser as sre_parse

ROOT = pathlib.Path(__file__).resolve().parents[1]
SIZE = 64 * 1024
MODULES = ("checks", "library", "record")
RUNS = (" ", "\t", "\n", "\r", "a", "1", "{", "}", "(", "-", "+", ",", ".", "z")


def python_patterns() -> list[tuple[str, int, str]]:
    """(pattern, flags, how the code applies it) for each `re` call in the modules a paste goes through."""
    found = []
    for name in MODULES:
        module = importlib.import_module(f"shaderbruecke.{name}")
        text = (ROOT / f"{name}.py").read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                    and node.func.attr != "escape"):
                continue
            if not isinstance(node.args[0], (ast.Constant, ast.JoinedStr)):
                continue                                    # rule["pattern"]: the lint table, below
            flags = 0
            for value in [*node.args[1:], *(keyword.value for keyword in node.keywords)]:
                for part in ast.walk(value):
                    if isinstance(part, ast.Attribute) and isinstance(getattr(re, part.attr, None), re.RegexFlag):
                        flags |= getattr(re, part.attr)
            how = {node.func.attr}
            if node.func.attr == "compile":
                name_of = next(target.id for statement in ast.walk(ast.parse(text)) if isinstance(statement, ast.Assign)
                               and ast.dump(statement.value) == ast.dump(node) for target in statement.targets)
                how = set(re.findall(rf"\b{name_of}\.(\w+)\(", text))
            found += [(_text(node.args[0], module), flags, one) for one in sorted(how)]
    return found + [(pattern, 0, "finditer") for pattern in _lint_patterns()]


def desktop_patterns() -> list[tuple[str, str]]:
    """(pattern, flags) for each regex literal of the Desktop half's lint and Lab, and the lint table."""
    text = (ROOT / "desktop" / "plugin.js").read_text(encoding="utf-8")
    lint = text[text.index("const SLIDER_RE = "):text.index("function decodeDataUrl(")]
    lab = "\n".join(re.findall(r"^const (?:LEARN_RE|GL_ERROR_RE) = .*$", text, re.M))
    literal = re.compile(r"(?:= |\()/((?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+)/([a-z]*)")
    return literal.findall(lint) + literal.findall(lab) + [(pattern, "g") for pattern in _lint_patterns()]


def _lint_patterns() -> list[str]:
    rules = json.loads((ROOT / "lint_rules.json").read_text(encoding="utf-8"))["rules"]
    return [rule["pattern"] for rule in rules if "pattern" in rule]


def _text(node, module) -> str:
    if isinstance(node, ast.Constant):
        return node.value
    return "".join(part.value if isinstance(part, ast.Constant) else
                   str(getattr(module, getattr(part.value, "id", ""), "name")) for part in node.values)


def _accepts(op, value, char: str) -> bool:
    code = ord(char)
    if op is sre.LITERAL:
        return code == value
    if op is sre.NOT_LITERAL:
        return code != value
    if op is sre.ANY:
        return char != "\n"
    if op is not sre.IN:
        return False
    categories = {sre.CATEGORY_SPACE: char.isspace(), sre.CATEGORY_NOT_SPACE: not char.isspace(),
                  sre.CATEGORY_DIGIT: char.isdigit(), sre.CATEGORY_NOT_DIGIT: not char.isdigit(),
                  sre.CATEGORY_WORD: char.isalnum() or char == "_",
                  sre.CATEGORY_NOT_WORD: not (char.isalnum() or char == "_")}
    negated = value[0][0] is sre.NEGATE
    hit = any((kind is sre.LITERAL and code == what) or (kind is sre.RANGE and what[0] <= code <= what[1])
              or (kind is sre.CATEGORY and categories.get(what, False)) for kind, what in value)
    return hit != negated


def attacks(pattern: str) -> list[str]:
    runs: set[tuple[str, str]] = set()

    def walk(items, leads: list[str]) -> list[str]:
        for op, value in items:
            if op in (sre.MAX_REPEAT, sre.MIN_REPEAT):
                low, high, inner = value
                once = walk(inner, leads)
                if high is sre.MAXREPEAT and len(inner) == 1:
                    runs.update((lead, char) for lead in leads for char in RUNS if _accepts(*inner[0], char))
                leads = list(dict.fromkeys(([] if low else leads) + once))[:12]
            elif op is sre.SUBPATTERN:
                leads = walk(value[3], leads)
            elif op is sre.BRANCH:
                leads = list(dict.fromkeys(lead for branch in value[1] for lead in walk(branch, leads)))[:12]
            elif op in (sre.LITERAL, sre.NOT_LITERAL, sre.ANY, sre.IN):
                char = chr(value) if op is sre.LITERAL else \
                    next(c for c in "a1 " + "".join(RUNS) + "234bfluxBCNS" if _accepts(op, value, c))
                leads = [lead + char for lead in leads]
        return leads

    ends = walk(sre_parse.parse(pattern), [""])
    texts = [lead + char * SIZE + "!" for lead, char in runs]
    texts += [(lead + char * 40 + "!") * (SIZE // (len(lead) + 41)) for lead, char in runs]
    texts += [(lead + char * 1000) * (SIZE // (len(lead) + 1000)) for lead, char in runs]
    texts += [end * (SIZE // max(1, len(end))) for end in ends]
    return [text[:SIZE + 200] for text in texts]
