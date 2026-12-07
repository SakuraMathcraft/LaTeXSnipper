"""Resolve ownership and reading order at formula and prose boundaries."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

from .adapters.formula_detector import FormulaBox
from .formula_latex import compose_aligned_formula
from .formula_latex import formula_text as tex_text
from .formula_lines import (
    split_formula_line_crops,
    split_formula_note_rows,
)
from .formula_pipeline import FormulaPipeline
from .formula_structure import formula_prose_cuts
from .geometry import (
    box_area,
    box_to_xyxy,
    crop_ocr_box,
    overlap_ratio,
    union_box,
    xyxy_to_box,
    y_overlap_ratio,
)
from .image import rgb_to_bgr
from .latex_alignment import find_alignment_relation
from .latex_quality import (
    has_severe_latex_quality_issue,
    latex_quality_flags,
)
from .layout import group_blocks_into_lines
from .results import (
    Box4P,
    MathCraftBlock,
)
from .text_pipeline import TextPipeline

_WEAK_DISPLAY_FORMULA_SCORE = 0.40
_PROSE_CONFIRMATION_SCORE = 0.85
_PROSE_LINE = re.compile(r"[\w\s,.;:!?，。；：！？‘’“”'\"-]+")
_HAN_LETTERS = re.compile(r"[\u3400-\u9fff]")
_CJK_PARENTHETICAL = re.compile(r"[（(][^()（）\n]+[）)]")
_ENGLISH_WORDS = re.compile(r"\b[A-Za-z]{2,}\b")
_ROW_NOTE = re.compile(r"[\u3400-\u9fff\s（）()，、]{2,28}")
_ORPHAN_LITERAL_SCRIPT = re.compile(r"[_^]\{([A-Za-z]|[0-9]{1,3})\}")


def filter_prose_from_formula_boxes(
    rgb: np.ndarray,
    formula_boxes: tuple[FormulaBox, ...],
    read_lines: Callable[[list[np.ndarray]], list[tuple[str, float]]],
) -> tuple[FormulaBox, ...]:
    candidates: list[tuple[int, Box4P, tuple[int, ...]]] = []
    for index, box in enumerate(formula_boxes):
        if box.label != "isolated":
            continue
        x1, y1, x2, y2 = box_to_xyxy(box.box)
        height = y2 - y1
        if box.score < _WEAK_DISPLAY_FORMULA_SCORE and x2 - x1 >= 5 * height:
            candidates.append((index, box.box, ()))
            for child in formula_boxes:
                if (
                    child.label != "isolated"
                    or child.score < box.score + 0.20
                    or overlap_ratio(child.box, box.box) < 0.9
                ):
                    continue
                _, child_top, _, child_bottom = box_to_xyxy(child.box)
                for top, bottom in ((y1, child_top - 2), (child_bottom + 2, y2)):
                    if bottom - top >= 0.22 * height:
                        candidates.append((index, xyxy_to_box(x1, top, x2, bottom), ()))
        children = sorted(
            (box_to_xyxy(child.box), other_index)
            for other_index, child in enumerate(formula_boxes)
            if child.label == "embedding"
            and overlap_ratio(child.box, box.box) >= 0.85
            and box_area(child.box) < box_area(box.box) * 0.75
        )
        for position, ((_, top, left, bottom), _) in enumerate(children):
            if bottom - top < 0.58 * height:
                continue
            right = children[position + 1][0][0] if position + 1 < len(children) else x2
            if right - left >= 0.8 * height:
                gap = xyxy_to_box(left, y1, right, y2)
                candidates.append((index, gap, ()))
                if right < x2 - 0.5 * height:
                    tail = xyxy_to_box(left, y1, x2, y2)
                    trailing = tuple(other for _, other in children[position + 1 :])
                    candidates.append((index, tail, trailing))
    if not candidates:
        return formula_boxes
    crops = [rgb_to_bgr(crop_ocr_box(rgb, box)) for _, box, _ in candidates]
    results = read_lines(
        crops,
    )
    prose_indices: set[int] = set()
    for (index, box, trailing), (text, score) in zip(candidates, results, strict=True):
        text = text.strip()
        if score < _PROSE_CONFIRMATION_SCORE:
            continue
        if is_cjk_parenthetical(text):
            prose_indices.update((index, *trailing))
        elif not trailing and (
            is_prose_line(text)
            or (
                box != formula_boxes[index].box
                and len(text) >= 2
                and all(_HAN_LETTERS.fullmatch(char) for char in text)
            )
        ):
            prose_indices.add(index)
    return tuple(
        box for index, box in enumerate(formula_boxes) if index not in prose_indices
    )


class MixedBoundaries:
    def __init__(self, formula: FormulaPipeline, text: TextPipeline) -> None:
        self.formula = formula
        self.text = text

    def attach_formula_notes(
        self,
        rgb: np.ndarray,
        formulas: list[MathCraftBlock],
        texts: list[MathCraftBlock],
    ) -> tuple[list[MathCraftBlock], list[MathCraftBlock]]:
        formulas, texts = _assemble_annotated_equations(formulas, texts)
        notes = [
            (index, block)
            for index, block in enumerate(texts)
            if block.score >= _PROSE_CONFIRMATION_SCORE
            and is_cjk_parenthetical(block.text)
        ]
        if not notes:
            return formulas, texts
        used_notes: set[int] = set()
        covered_formulas: set[int] = set()
        assembled = list(formulas)
        self._attach_display_notes(
            rgb, formulas, notes, assembled, used_notes, covered_formulas
        )
        self._attach_inline_notes(notes, assembled, used_notes, covered_formulas)
        return (
            [
                block
                for index, block in enumerate(assembled)
                if index not in covered_formulas
            ],
            [block for index, block in enumerate(texts) if index not in used_notes],
        )

    def _attach_display_notes(
        self,
        rgb: np.ndarray,
        formulas: list[MathCraftBlock],
        notes: list[tuple[int, MathCraftBlock]],
        assembled: list[MathCraftBlock],
        used_notes: set[int],
        covered_formulas: set[int],
    ) -> None:
        for index, block in enumerate(formulas):
            if index in covered_formulas:
                continue
            x1, y1, x2, y2 = box_to_xyxy(block.box)
            if block.kind != "isolated" and not re.search(
                r"\\begin\s*\{\s*(?:array|aligned)\s*\}", block.text
            ):
                continue
            nearby = []
            for note_index, note in notes:
                nx1, ny1, nx2, ny2 = box_to_xyxy(note.box)
                if (
                    note_index not in used_notes
                    and -3 <= nx1 - x2 <= 1.8 * (ny2 - ny1)
                    and y_overlap_ratio(block.box, note.box) >= 0.65
                    and not any(
                        other != index
                        and x2 + 3 < box_to_xyxy(formula.box)[0] < nx1 - 3
                        and y_overlap_ratio(note.box, formula.box) >= 0.65
                        for other, formula in enumerate(formulas)
                    )
                ):
                    nearby.append((note_index, note, nx2, (ny1 + ny2) / 2))
            if not nearby:
                continue
            if len(nearby) == 1 and block.kind == "isolated":
                note_index, note, right, _ = nearby[0]
                if y_overlap_ratio(block.box, note.box) < 0.8:
                    continue
                latex = block.text + r" \quad " + tex_text(note.text)
            else:
                left, top, right_edge, bottom = map(round, (x1, y1, x2, y2))
                crop = rgb[max(0, top) : bottom, max(0, left) : right_edge]
                rows = split_formula_line_crops(crop)
                nearby.sort(key=lambda item: item[3])
                if len(rows) != len(nearby) and len(nearby) >= 2:
                    notes_y = [box_to_xyxy(item[1].box)[1::2] for item in nearby]
                    rows = split_formula_note_rows(
                        crop,
                        [
                            (round(prev[1]) - top - 3, round(next_note[0]) - top + 3)
                            for prev, next_note in zip(
                                notes_y, notes_y[1:], strict=False
                            )
                        ],
                    )
                if len(rows) != len(nearby) or len(rows) < 2:
                    continue
                if any(
                    not top + row.box[1] - 6 <= middle <= top + row.box[3] + 6
                    for row, (_, _, _, middle) in zip(rows, nearby, strict=True)
                ):
                    continue
                reads = self.formula.decode_batch(
                    [row.image for row in rows],
                )
                if any(
                    not text or has_severe_latex_quality_issue(text)
                    for text, _ in reads
                ):
                    continue
                latex = compose_aligned_formula(
                    [
                        f"{text} \\quad {tex_text(note.text)}"
                        for (text, _), (_, note, _, _) in zip(
                            reads, nearby, strict=True
                        )
                    ]
                )
                right = max(item[2] for item in nearby)
                covered_formulas.update(
                    other
                    for other, formula in enumerate(formulas)
                    if other != index and overlap_ratio(formula.box, block.box) >= 0.9
                )
            used_notes.update(item[0] for item in nearby)
            assembled[index] = replace(
                block,
                kind="isolated",
                text=latex,
                box=xyxy_to_box(x1, y1, right, y2),
                confidence_flags=latex_quality_flags(latex),
            )

    @staticmethod
    def _attach_inline_notes(
        notes: list[tuple[int, MathCraftBlock]],
        assembled: list[MathCraftBlock],
        used_notes: set[int],
        covered_formulas: set[int],
    ) -> None:
        siblings = []
        for note_index, note in notes:
            if note_index in used_notes:
                continue
            nx1, ny1, nx2, ny2 = box_to_xyxy(note.box)
            candidates = [
                (index, block)
                for index, block in enumerate(assembled)
                if index not in covered_formulas
                and block.kind == "embedding"
                and y_overlap_ratio(block.box, note.box) >= 0.8
                and -3 <= nx1 - box_to_xyxy(block.box)[2] <= 2.2 * (ny2 - ny1)
                and find_alignment_relation(block.text) is not None
            ]
            if len(candidates) == 1:
                index, block = candidates[0]
                siblings.append(
                    (ny1, nx1, nx2, ny2 - ny1, index, note_index, block, note)
                )
        siblings.sort(key=lambda item: item[0])
        for first, second in zip(siblings, siblings[1:], strict=False):
            (
                top,
                label_left,
                label_right,
                line_height,
                index,
                note_index,
                block,
                note,
            ) = first
            (
                next_top,
                next_label_left,
                next_label_right,
                _,
                next_index,
                next_note_index,
                tail,
                tail_note,
            ) = second
            if (
                index == next_index
                or index in covered_formulas
                or note_index in used_notes
                or next_note_index in used_notes
                or not 0.65 * line_height <= next_top - top <= 1.75 * line_height
                or abs(next_label_left - label_left) > line_height * 0.5
                or not tail.text.lstrip().startswith("=")
                or block.text.lstrip().startswith("=")
            ):
                continue
            x1, y1, _, _ = box_to_xyxy(block.box)
            tx1, _, _, ty2 = box_to_xyxy(tail.box)
            latex = compose_aligned_formula(
                [
                    f"{formula.text} \\quad {tex_text(label.text)}"
                    for formula, label in ((block, note), (tail, tail_note))
                ]
            )
            assembled[index] = replace(
                block,
                kind="isolated",
                text=latex,
                box=xyxy_to_box(
                    min(x1, tx1), y1, max(label_right, next_label_right), ty2
                ),
                confidence_flags=latex_quality_flags(latex),
            )
            covered_formulas.add(next_index)
            used_notes.update((note_index, next_note_index))

    def repair_inline_formula_boundaries(
        self,
        rgb: np.ndarray,
        blocks: list[MathCraftBlock],
    ) -> list[MathCraftBlock]:
        candidates = []
        for index, block in enumerate(blocks):
            if (
                block.kind != "embedding"
                or "\\text" in block.text
                or "\\begin" in block.text
            ):
                continue
            left, top, right, bottom = map(round, box_to_xyxy(block.box))
            width, height = right - left, bottom - top
            compact = "".join(block.text.split())
            narrow = width <= 0.82 * height and not compact.isalnum()
            orphan = (
                _ORPHAN_LITERAL_SCRIPT.fullmatch(compact)
                if width <= 1.8 * height
                else None
            )
            han_candidate = (
                width <= 1.25 * height and block.score <= 0.62 and not compact.isalnum()
            )
            crossing = width >= 2.35 * height and block.score <= 0.90 and "=" in compact
            crossing |= (
                width >= 2.35 * height
                and block.score <= 0.93
                and any(op in compact for op in ("<", ">"))
            )
            if narrow or orphan or han_candidate or crossing:
                left, top = max(0, left), max(0, top)
                crop = rgb[top:bottom, left:right]
                if crop.size:
                    candidates.append(
                        (
                            index,
                            crop,
                            left,
                            top,
                            right,
                            bottom,
                            narrow,
                            orphan,
                            han_candidate,
                        )
                    )
        if not candidates:
            return blocks
        reads = self.text.read_positioned(
            [rgb_to_bgr(crop) for _, crop, *_ in candidates],
        )
        updates: dict[int, list[MathCraftBlock]] = {}
        jobs = []
        uncertain_glyphs = []
        han_contexts = []
        for (
            index,
            crop,
            left,
            top,
            right,
            bottom,
            narrow,
            orphan,
            han_candidate,
        ), words in zip(candidates, reads, strict=True):
            block = blocks[index]
            if narrow or orphan or han_candidate:
                cutoff = 0.74 if block.text.startswith(("^", "_")) else 0.91
                if (
                    orphan
                    and len(words) == 1
                    and words[0].text == orphan[1]
                    and words[0].score >= 0.90
                ):
                    updates[index] = [
                        replace(block, text=orphan[1], confidence_flags=())
                    ]
                elif (
                    narrow
                    and len(words) == 1
                    and re.fullmatch(r"[A-Za-z0-9]", words[0].text)
                    and words[0].score >= cutoff
                ):
                    updates[index] = [
                        replace(block, text=words[0].text, confidence_flags=())
                    ]
                else:
                    height = bottom - top
                    if (
                        han_candidate
                        and len(words) == 1
                        and _HAN_LETTERS.fullmatch(words[0].text)
                        and words[0].score >= 0.96
                    ):
                        start = max(0, left - 3 * height)
                        window = rgb[
                            max(0, top - height // 5) : bottom + height // 5,
                            start : right + 3 * height,
                        ]
                        han_contexts.append(
                            (
                                index,
                                left - start,
                                right - start,
                                height,
                                words[0],
                                window,
                            )
                        )
                    if narrow:
                        context_left = max(0, left - height * 7)
                        context = rgb[
                            max(0, top - height // 6) : bottom + height // 11,
                            context_left : right + height * 7,
                        ]
                        uncertain_glyphs.append(
                            (index, left - context_left, right - context_left, context)
                        )
                continue
            for start, end in formula_prose_cuts(crop, words, 0.95):
                if end - start < min(10, (bottom - top) // 2):
                    continue
                box = xyxy_to_box(left + start, top, min(right, left + end), bottom)
                jobs.append((index, box, crop[:, start:end]))
        if uncertain_glyphs:
            contexts = self.text.read_positioned(
                [rgb_to_bgr(context) for _, _, _, context in uncertain_glyphs],
            )
            for (index, left, right, _), words in zip(
                uncertain_glyphs, contexts, strict=True
            ):
                if not any(_HAN_LETTERS.search(word.text) for word in words):
                    continue
                letters = [
                    word.text
                    for word in words
                    if left <= word.start <= word.end <= right
                    and word.score >= 0.94
                    and re.fullmatch(r"[A-Za-z0-9]", word.text)
                ]
                if len(letters) == 1:
                    updates[index] = [
                        replace(blocks[index], text=letters[0], confidence_flags=())
                    ]
        if han_contexts:
            contexts = self.text.read_positioned(
                [rgb_to_bgr(context) for *_, context in han_contexts], characters=True
            )
            for (index, left, right, height, local, _), chars in zip(
                han_contexts, contexts, strict=True
            ):
                nearby = [
                    char
                    for char in chars
                    if _HAN_LETTERS.fullmatch(char.text) and char.score >= 0.94
                ]
                inside = [char for char in nearby if left <= char.start <= right]
                if (
                    len(inside) == 1
                    and inside[0].text == local.text
                    and any(
                        left - 1.5 * height <= char.start < left
                        or right < char.start <= right + 1.5 * height
                        for char in nearby
                    )
                ):
                    updates[index] = [
                        replace(
                            blocks[index],
                            kind="text",
                            text=local.text,
                            score=min(inside[0].score, local.score),
                            source="text_rec",
                            confidence_flags=(),
                        )
                    ]
        if jobs:
            formulas = self.formula.decode_batch(
                [crop for _, _, crop in jobs],
            )
            rejected = set()
            for (index, box, _), (text, score) in zip(jobs, formulas, strict=True):
                if (
                    not text
                    or has_severe_latex_quality_issue(text)
                    or text.startswith(("^", "_"))
                ):
                    rejected.add(index)
                    continue
                updates.setdefault(index, []).append(
                    replace(
                        blocks[index],
                        box=box,
                        text=text,
                        score=score,
                        confidence_flags=latex_quality_flags(text),
                    )
                )
            for index in rejected:
                updates.pop(index, None)
        return [
            piece
            for index, block in enumerate(blocks)
            for piece in updates.get(index, [block])
        ]


def _assemble_annotated_equations(
    formulas: list[MathCraftBlock], texts: list[MathCraftBlock]
) -> tuple[list[MathCraftBlock], list[MathCraftBlock]]:
    if (
        len(formulas) < 2
        or sum(bool(_ROW_NOTE.fullmatch(b.text.strip())) for b in texts) < 2
    ):
        return formulas, texts
    groups: list[list[tuple[MathCraftBlock, MathCraftBlock | None]]] = []
    active: list[tuple[MathCraftBlock, MathCraftBlock | None]] = []
    for line in group_blocks_into_lines(formulas + texts, two_column_layout=False):
        pair = _annotated_equation_row(line)
        if pair is None or (active and not _adjacent_equations(active[-1][0], pair[0])):
            if sum(note is not None for _, note in active) >= 2:
                groups.append(active)
            active = []
        if pair is not None:
            active.append(pair)
    if sum(note is not None for _, note in active) >= 2:
        groups.append(active)
    if not groups:
        return formulas, texts

    replacements: dict[int, MathCraftBlock] = {}
    consumed: set[int] = set()
    for group in groups:
        first = group[0][0]
        members = [block for pair in group for block in pair if block is not None]
        latex = compose_aligned_formula(
            [
                f"{formula.text} \\quad {tex_text(note.text)}" if note else formula.text
                for formula, note in group
            ]
        )
        if has_severe_latex_quality_issue(latex):
            continue
        replacements[id(first)] = replace(
            first,
            kind="isolated",
            box=union_box([block.box for block in members]),
            text=latex,
            score=min(block.score for block in members),
            confidence_flags=latex_quality_flags(latex),
        )
        consumed.update(id(block) for block in members if block is not first)
    return (
        [replacements.get(id(b), b) for b in formulas if id(b) not in consumed],
        [b for b in texts if id(b) not in consumed],
    )


def _annotated_equation_row(
    line: tuple[MathCraftBlock, ...],
) -> tuple[MathCraftBlock, MathCraftBlock | None] | None:
    if len(line) not in {1, 2}:
        return None
    formula = line[0]
    if (
        formula.kind not in {"embedding", "isolated"}
        or not find_alignment_relation(formula.text)
        or r"\begin" in formula.text
        or r"\tag" in formula.text
        or has_severe_latex_quality_issue(formula.text)
    ):
        return None
    if len(line) == 1:
        return formula, None
    note = line[1]
    if (
        note.kind != "text"
        or note.score < _PROSE_CONFIRMATION_SCORE
        or not _ROW_NOTE.fullmatch(note.text.strip())
        or not _HAN_LETTERS.search(note.text)
    ):
        return None
    _, y1, x2, y2 = box_to_xyxy(formula.box)
    gap = box_to_xyxy(note.box)[0] - x2
    if gap < -0.08 * (y2 - y1) or gap > 3 * (y2 - y1):
        return None
    return formula, note


def _adjacent_equations(first: MathCraftBlock, second: MathCraftBlock) -> bool:
    x1, y1, x2, y2 = box_to_xyxy(first.box)
    nx1, ny1, nx2, ny2 = box_to_xyxy(second.box)
    height = max(y2 - y1, ny2 - ny1)
    return -0.1 * height <= ny1 - y2 <= 0.75 * height and min(x2, nx2) - max(
        x1, nx1
    ) >= 0.65 * min(x2 - x1, nx2 - nx1)


def is_cjk_parenthetical(text: str) -> bool:
    return bool(_CJK_PARENTHETICAL.fullmatch(text) and _HAN_LETTERS.search(text))


def is_prose_line(text: str) -> bool:
    if _PROSE_LINE.fullmatch(text) is None:
        return False
    han_count = len(_HAN_LETTERS.findall(text))
    return (han_count >= 8 and han_count >= len(text) * 0.7) or len(
        _ENGLISH_WORDS.findall(text)
    ) >= 5
