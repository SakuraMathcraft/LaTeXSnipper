"""Parse and compose LaTeX emitted by formula recognition."""

from __future__ import annotations

import re
from dataclasses import dataclass
from unicodedata import normalize

from .latex_alignment import align_latex_relation_lines

_BEGIN_END_RE = re.compile(r"\\(begin|end)\s*\{\s*([\w*]+)\s*\}")
_LEFT_RIGHT_TOKEN_RE = re.compile(r"\\(left|right)(?![A-Za-z])")
_INVISIBLE_LEFT_RIGHT_RE = re.compile(r"\\(?:left|right)(?![A-Za-z])\s*\.")
_LEFT_RIGHT_PREFIX_RE = re.compile(r"\\(?:left|right)(?![A-Za-z])\s*")
_ROW_BREAK_RE = re.compile(r"(?<!\\)(?:\\\\)+")
_CASES = re.compile(r"\\begin\s*\{\s*cases\s*\}")
_LEFT_BRACE_SYSTEM = re.compile(
    r"\\left\s*\\\{\s*\\begin\s*\{\s*(?:aligned|array)\s*\}"
)
_HAN = re.compile(r"[\u3400-\u9fff]")
_CJK_OPERAND = re.compile(
    r"(?:(?P<function>[A-Za-z]+)\()?(?P<text>[\u3400-\u9fff]{2,})(?P<closing>\))?"
)
_CJK_ANNOTATION = re.compile(
    r"(?P<before>[A-Za-z]?)(?P<text>[\u3400-\u9fff]{1,8})(?P<after>[A-Za-z]?)"
)
_CJK_MIXED_SCRIPT = re.compile(
    r"([\u3400-\u9fff]{1,6})([A-Za-z]|[0-9]{1,3})([\u3400-\u9fff]{1,6})"
)
_FRACTION = re.compile(r"\\(?:dfrac|tfrac|frac)(?![A-Za-z])")
_SQRT = re.compile(r"\\sqrt(?![A-Za-z])")
_NAMED_OPERATOR_SCRIPTS = re.compile(
    r"\\operatorname\*?\s*\{[^{}]+\}\s*(?:_\s*\{[^{}]+\}\s*\^|\^\s*\{[^{}]+\}\s*_)"
)
_TEX_TEXT_ESCAPE = {
    "\\": r"\textbackslash{}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    **{char: "\\" + char for char in "{}%$#_&"},
}


def compose_aligned_formula(lines: list[str] | tuple[str, ...]) -> str:
    cleaned = [make_render_safe(_strip_formula_wrappers(line)) for line in lines]
    cleaned = [line for line in cleaned if line]
    if len(cleaned) <= 1:
        return cleaned[0] if cleaned else ""
    body = " \\\\\n".join(align_latex_relation_lines(cleaned))
    return "\\begin{aligned}\n" + body + "\n\\end{aligned}"


def compose_formula_line(segments: list[str] | tuple[str, ...]) -> str:
    cleaned = [_strip_formula_wrappers(segment) for segment in segments]
    line = " ".join(segment for segment in cleaned if segment).strip()
    return make_render_safe(line)


def make_render_safe(text: str) -> str:
    return _make_tex_groups_render_safe(
        _make_alignment_tabs_render_safe(
            _make_double_scripts_render_safe(_make_left_right_render_safe(text))
        )
    )


def _strip_formula_wrappers(line: str) -> str:
    text = str(line or "").strip()
    environments = _environment_spans(text)
    start = 0
    parts = []
    for match in _BEGIN_END_RE.finditer(text):
        if match.start() < start or any(
            left <= match.start() < right for left, right in environments
        ):
            continue
        parts.append(text[start : match.start()])
        start = match.end()
        if match.groups() == ("begin", "array"):
            columns = _tex_group_range(text, start)
            if columns is not None:
                start = columns[1] + 1
    return _strip_outer_group("".join(parts) + text[start:])


def _environment_spans(text: str) -> list[tuple[int, int]]:
    stack: list[re.Match[str]] = []
    spans = []
    for match in _BEGIN_END_RE.finditer(text):
        operation, name = match.groups()
        if operation == "begin":
            stack.append(match)
        elif stack and stack[-1][2] == name:
            opening = stack.pop()
            if name != "aligned" or _ROW_BREAK_RE.search(
                text, opening.end(), match.start()
            ):
                spans.append((opening.start(), match.end()))
    return spans


def _make_left_right_render_safe(text: str) -> str:
    if _contains_outer_row_break(text) and _LEFT_RIGHT_TOKEN_RE.search(text):
        text = _INVISIBLE_LEFT_RIGHT_RE.sub("", text)
        return _LEFT_RIGHT_PREFIX_RE.sub("", text).strip()
    if _left_right_tokens_are_balanced(text):
        return text
    text = _INVISIBLE_LEFT_RIGHT_RE.sub("", text)
    return _LEFT_RIGHT_PREFIX_RE.sub("", text).strip()


def _left_right_tokens_are_balanced(text: str) -> bool:
    depth = 0
    for match in _LEFT_RIGHT_TOKEN_RE.finditer(text):
        if match.group(1) == "left":
            depth += 1
            continue
        depth -= 1
        if depth < 0:
            return False
    return depth == 0


def _make_tex_groups_render_safe(text: str) -> str:
    text, missing_closers = _balance_tex_groups(text)
    if missing_closers <= 0:
        return text
    return f"{text}{'}' * missing_closers}"


def _balance_tex_groups(text: str) -> tuple[str, int]:
    depth = 0
    chars: list[str] = []
    for index, char in enumerate(text):
        if char not in "{}" or _is_escaped(text, index):
            chars.append(char)
            continue
        if char == "{":
            depth += 1
            chars.append(char)
        elif depth > 0:
            depth -= 1
            chars.append(char)
    return "".join(chars).strip(), depth


def _is_escaped(text: str, index: int) -> bool:
    backslashes = 0
    pos = index - 1
    while pos >= 0 and text[pos] == "\\":
        backslashes += 1
        pos -= 1
    return backslashes % 2 == 1


def _make_alignment_tabs_render_safe(text: str) -> str:
    if "&" not in text:
        return text
    environments = _environment_spans(text)
    parts: list[str] = []
    for index, char in enumerate(text):
        if (
            char == "&"
            and not _is_escaped(text, index)
            and not any(left <= index < right for left, right in environments)
        ):
            parts.append(r"\quad ")
        else:
            parts.append(char)
    return "".join(parts).strip()


def _contains_outer_row_break(text: str) -> bool:
    environments = _environment_spans(text)
    return any(
        not any(left <= row.start() < right for left, right in environments)
        for row in _ROW_BREAK_RE.finditer(text)
    )


def _make_double_scripts_render_safe(text: str) -> str:
    index = 0
    while index < len(text):
        char = text[index]
        if char not in "^_" or _is_escaped(text, index):
            index += 1
            continue
        atom_start = _find_scripted_atom_start(text, index)
        if atom_start is None:
            index += 1
            continue
        atom = text[atom_start:index]
        if not _atom_has_top_level_script(atom, char):
            index += 1
            continue
        text = f"{text[:atom_start]}{{{atom.rstrip()}}}{text[index:]}"
        index += 2
    return text


def _find_scripted_atom_start(text: str, script_index: int) -> int | None:
    pos = _skip_space_left(text, script_index - 1)
    if pos < 0:
        return None
    while True:
        before_arg = _skip_script_argument_left(text, pos)
        before_arg = _skip_space_left(text, before_arg)
        if (
            before_arg >= 0
            and text[before_arg] in "^_"
            and not _is_escaped(text, before_arg)
        ):
            pos = _skip_space_left(text, before_arg - 1)
            if pos < 0:
                return None
            continue
        break
    return _find_base_start_left(text, pos)


def _skip_space_left(text: str, pos: int) -> int:
    while pos >= 0 and text[pos].isspace():
        pos -= 1
    return pos


def _skip_script_argument_left(text: str, pos: int) -> int:
    pos = _skip_space_left(text, pos)
    if pos < 0:
        return pos
    if text[pos] == "}" and not _is_escaped(text, pos):
        start = _find_matching_open_brace(text, pos)
        return start - 1 if start is not None else pos - 1
    if text[pos].isalpha():
        while pos >= 0 and text[pos].isalpha():
            pos -= 1
        if pos >= 0 and text[pos] == "\\":
            pos -= 1
        return pos
    return pos - 1


def _find_base_start_left(text: str, pos: int) -> int | None:
    pos = _skip_space_left(text, pos)
    if pos < 0:
        return None
    if text[pos] == "}" and not _is_escaped(text, pos):
        start = _find_matching_open_brace(text, pos)
        return start if start is not None else pos
    if text[pos].isalpha():
        while pos >= 0 and text[pos].isalpha():
            pos -= 1
        if pos >= 0 and text[pos] == "\\":
            return pos
        return pos + 1
    return pos


def _find_matching_open_brace(text: str, close_index: int) -> int | None:
    depth = 0
    for index in range(close_index, -1, -1):
        char = text[index]
        if char not in "{}" or _is_escaped(text, index):
            continue
        if char == "}":
            depth += 1
        else:
            depth -= 1
            if depth == 0:
                return index
    return None


def _atom_has_top_level_script(atom: str, script: str) -> bool:
    depth = 0
    for index, char in enumerate(atom):
        if char in "{}" and not _is_escaped(atom, index):
            depth += 1 if char == "{" else -1
            depth = max(depth, 0)
            continue
        if depth == 0 and char == script and not _is_escaped(atom, index):
            return True
    return False


def _strip_outer_group(text: str) -> str:
    stripped = text.strip()
    if _tex_group_range(stripped, 0) == (1, len(stripped) - 1):
        return stripped[1:-1].strip()
    return stripped


def case_prefix(latex: str) -> str | None:
    match = _CASES.search(latex) or _LEFT_BRACE_SYSTEM.search(latex)
    if match is None:
        return None
    prefix = latex[: match.start()].strip()
    if prefix.endswith(r"\left\{"):
        return prefix.removesuffix(r"\left\{").rstrip()
    return prefix


def unindexed_radical_offset(text: str) -> int | None:
    matches = list(_SQRT.finditer(text))
    if len(matches) != 1:
        return None
    end = matches[0].end()
    return end if text[end:].lstrip().startswith("{") else None


def _row_ranges(body: str) -> list[tuple[int, int]]:
    breaks = list(_ROW_BREAK_RE.finditer(body))
    starts = [0, *(match.end() for match in breaks)]
    ends = [*(match.start() for match in breaks), len(body)]
    return [(a, b) for a, b in zip(starts, ends, strict=True) if body[a:b].strip()]


def case_cells(text: str) -> tuple[tuple[int, int], ...]:
    """Return source ranges for the value column of the cases environment."""
    return tuple(value for value, _ in _case_columns(text))


def case_conditions(text: str) -> tuple[str, ...]:
    """Return the condition column of a complete cases environment."""
    return tuple(text[slice(*condition)] for _, condition in _case_columns(text))


def _case_columns(
    text: str,
) -> tuple[tuple[tuple[int, int], tuple[int, int]], ...]:
    cases = _CASES.search(text)
    if cases is None:
        return ()
    start = cases.end()
    end = re.search(r"\\end\s*\{\s*cases\s*\}", text[start:])
    if end is None:
        return ()
    body = text[start : start + end.start()]
    ranges = []
    for left, right in _row_ranges(body):
        tab = body.find("&", left, right)
        if tab < 0 or _is_escaped(body, tab):
            return ()
        ranges.append(((start + left, start + tab), (start + tab + 1, start + right)))
    return tuple(ranges)


def case_value_ranges(text: str) -> tuple[tuple[int, int] | None, ...]:
    cells = case_cells(text)
    if not any(_NAMED_OPERATOR_SCRIPTS.search(text, *value) for value in cells):
        return ()
    return tuple(
        value if _NAMED_OPERATOR_SCRIPTS.search(text, *value) else None
        for value in cells
    )


def contains_han(text: str) -> bool:
    return _HAN.search(text) is not None


def has_formula_fraction(text: str) -> bool:
    return _FRACTION.search(text) is not None


def fraction_operand_ranges(text: str) -> tuple[tuple[int, int], ...]:
    matches = list(_FRACTION.finditer(text))
    if len(matches) != 1:
        return ()
    numerator = _tex_group_range(text, matches[0].end())
    if numerator is None:
        return ()
    denominator = _tex_group_range(text, numerator[1] + 1)
    return (numerator, denominator) if denominator is not None else ()


@dataclass(frozen=True)
class FormulaScript:
    marker: str
    span: tuple[int, int]


def formula_relations(text: str) -> tuple[tuple[int, FormulaScript | None], ...]:
    relations = []
    index = 0
    previous_script = None
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "{":
            group = _tex_group_range(text, index)
            if group is not None:
                index = group[1] + 1
                continue
        if char in "_^" and (field := _tex_group_range(text, index + 1)):
            previous_script = FormulaScript(char, field)
        elif char == "=":
            script = (
                previous_script
                if previous_script
                and not text[previous_script.span[1] + 1 : index].strip()
                else None
            )
            relations.append((index, script))
            previous_script = None
        index += 1
    return tuple(relations)


def atomic_formula_script(text: str) -> FormulaScript | None:
    """Locate the script of a single variable, possibly wrapped in groups."""
    start, end = 0, len(text)
    while (outer := _tex_group_range(text, start)) and not text[
        outer[1] + 1 : end
    ].strip():
        start, end = outer
    match = re.match(r"\s*(?:[A-Za-z]|\\[A-Za-z]+)\s*([_^])", text[start:end])
    if match and (field := _tex_group_range(text, start + match.end())):
        if field[1] < end and not text[field[1] + 1 : end].strip():
            return FormulaScript(match[1], field)
    return None


def _tex_group_range(text: str, start: int) -> tuple[int, int] | None:
    while start < len(text) and text[start].isspace():
        start += 1
    if start == len(text) or text[start] != "{":
        return None
    depth = 1
    cursor = start + 1
    while cursor < len(text):
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text[cursor] == "{":
            depth += 1
        elif text[cursor] == "}":
            depth -= 1
            if depth == 0:
                return start + 1, cursor
        cursor += 1
    return None


def recognized_mixed_script(text: str, latex: str) -> str | None:
    compact = "".join(normalize("NFKC", text).split())
    if not (match := _CJK_MIXED_SCRIPT.fullmatch(compact)):
        return None
    cursor = 0
    atoms = []
    while cursor < len(latex):
        if latex[cursor] == "\\":
            command = re.match(r"\\(?:[A-Za-z]+|.)", latex[cursor:])
            cursor += len(command[0]) if command else 1
        elif latex[cursor] == "{" and (group := _tex_group_range(latex, cursor)):
            cursor = group[1] + 1
        elif atom := re.match(r"[A-Za-z]+|[0-9]+", latex[cursor:]):
            atoms.append(atom[0])
            cursor += len(atom[0])
        else:
            cursor += 1
    if atoms != [match[2]]:
        return None
    return f"{formula_text(match[1])} {match[2]} {formula_text(match[3])}"


def recognized_cjk_slot(
    text: str, *, allow_function: bool, allow_variable: bool = False
) -> str | None:
    compact = "".join(text.split())
    if allow_variable:
        annotation = _CJK_ANNOTATION.fullmatch(compact)
        if annotation is not None:
            return (
                annotation["before"]
                + formula_text(annotation["text"])
                + annotation["after"]
            )
    match = _CJK_OPERAND.fullmatch(compact) if allow_function else None
    if match is not None:
        function = match["function"]
        if bool(function) != bool(match["closing"]):
            return None
        label = formula_text(match["text"])
        return f"{function}({label})" if function else label
    if (
        not allow_function
        and 0 < len(compact) <= 5
        and all(_HAN.fullmatch(char) for char in compact)
    ):
        return formula_text(compact)
    return None


def formula_text(value: str) -> str:
    escaped = "".join(_TEX_TEXT_ESCAPE.get(char, char) for char in value)
    return rf"\text{{{escaped}}}" if escaped else ""
