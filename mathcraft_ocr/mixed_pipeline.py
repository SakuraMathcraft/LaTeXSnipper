"""Recognize mixed pages by combining formula regions and a text source."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from .adapters.formula_detector import FormulaBox, detect_formula_boxes
from .equation_numbers import (
    bind_equation_numbers,
)
from .formula_latex import (
    atomic_formula_script,
    case_prefix,
    formula_relations,
    has_formula_fraction,
)
from .formula_lines import formula_boxes_ink_coverage
from .formula_pipeline import FormulaPipeline
from .geometry import (
    box_area,
    box_to_xyxy,
    crop_ocr_box,
    full_image_box,
    is_informative_ocr_box,
    offset_box,
    overlap_ratio,
    xyxy_to_box,
)
from .image import (
    ImageInput,
    content_region,
    load_image_rgb,
    normalize_formula_polarity,
)
from .latex_quality import latex_quality_flags
from .layout import annotate_blocks, merge_blocks_text, resolve_formula_text_conflicts
from .mixed_boundaries import MixedBoundaries, filter_prose_from_formula_boxes
from .mixed_structure import MixedStructures
from .pdf_text import has_native_columns, merge_pdf_structure, native_text_blocks
from .protocol import PdfTextLine
from .providers import ProviderInfo
from .results import MathCraftBlock, MixedRecognitionResult, OCRRegion
from .text_pipeline import TextPipeline

if TYPE_CHECKING:
    import numpy as np

_FORMULA_DOMINANT_MIN_INK_COVERAGE = 0.95


class MixedPipeline:
    def __init__(
        self,
        detector_dir: Path,
        provider_info: ProviderInfo,
        formula: FormulaPipeline,
        text: TextPipeline,
    ) -> None:
        self._detector_dir = detector_dir
        self._provider = provider_info
        self.formula = formula
        self.text = text
        self.structures = MixedStructures(formula, text)
        self.boundaries = MixedBoundaries(formula, text)

    def recognize(
        self,
        image: ImageInput,
        *,
        min_text_score: float,
        pdf_text_lines: list[PdfTextLine] | None,
    ) -> MixedRecognitionResult:
        rgb = load_image_rgb(image)
        height, width = rgb.shape[:2]
        bounds = (0, 0, width, height) if pdf_text_lines else content_region(rgb)
        left, top, right, bottom = bounds
        rgb = normalize_formula_polarity(rgb[top:bottom, left:right])
        result = self._recognize_rgb(rgb, min_text_score, pdf_text_lines)
        if bounds == (0, 0, width, height):
            return result
        return replace(
            result,
            blocks=tuple(
                replace(
                    block,
                    box=offset_box(block.box, left, top),
                    image_size=(width, height),
                )
                for block in result.blocks
            ),
            regions=tuple(
                replace(region, box=offset_box(region.box, left, top))
                for region in result.regions
            ),
        )

    def _recognize_rgb(
        self,
        rgb: np.ndarray,
        min_text_score: float,
        pdf_text_lines: list[PdfTextLine] | None,
    ) -> MixedRecognitionResult:
        height, width = rgb.shape[:2]
        size = width, height
        boxes = tuple(
            box
            for box in detect_formula_boxes(rgb, self._detector_dir, self._provider)
            if is_informative_ocr_box(
                rgb,
                box.box,
                min_width=4.0,
                min_height=4.0,
                min_area=24.0,
                blank_mean_threshold=252.0,
                blank_std_threshold=3.0,
            )
        )
        decoded = None
        if pdf_text_lines:
            decoded = self._decode_regions(rgb, boxes)
            native = native_text_blocks(pdf_text_lines, decoded, size)
            if native is not None:
                return self._result(
                    decoded,
                    native,
                    size,
                    native_two_columns=has_native_columns(pdf_text_lines),
                )

        raster_boxes = filter_prose_from_formula_boxes(rgb, boxes, self.text.read_lines)
        if not pdf_text_lines and is_formula_dominant_image(rgb, raster_boxes):
            block = self._full_image_formula(rgb, "formula_rec")
            incomplete = "mismatched_environment" in block.confidence_flags
            if case_prefix(block.text) is not None and (
                incomplete or r"\text" not in block.text
            ):
                block = (
                    self.structures.repair_formula_conditions(
                        rgb, block, min_text_score, require_han=not incomplete
                    )
                    or block
                )
            return self._result([block], [], size)

        formulas = (
            decoded
            if decoded is not None and boxes == raster_boxes
            else self._decode_regions(rgb, raster_boxes)
        )
        formulas = self._recover_formula_regions(rgb, formulas, min_text_score)
        texts = self.text.read_around_formulas(
            rgb,
            tuple(block.box for block in formulas if block.kind != "text"),
            min_text_score,
        )
        texts.extend(block for block in formulas if block.kind == "text")
        formulas = [block for block in formulas if block.kind != "text"]
        formulas, texts = self.boundaries.attach_formula_notes(rgb, formulas, texts)
        if pdf_text_lines:
            texts = merge_pdf_structure(pdf_text_lines, texts, size)
        if not formulas and not texts:
            formulas = [self._full_image_formula(rgb, "formula_fallback")]
        return self._result(formulas, texts, size)

    def _full_image_formula(self, rgb: np.ndarray, source: str) -> MathCraftBlock:
        text, score = self.formula.recognize(rgb)
        return MathCraftBlock(
            "formula",
            full_image_box(rgb),
            text,
            score,
            source,
            is_display=True,
            confidence_flags=latex_quality_flags(text),
        )

    def _decode_regions(
        self, rgb: np.ndarray, boxes: tuple[FormulaBox, ...]
    ) -> list[MathCraftBlock]:
        if not boxes:
            return []
        reads = self.formula.recognize_many(
            [crop_ocr_box(rgb, box.box) for box in boxes]
        )
        return [
            _decoded_region(box, read) for box, read in zip(boxes, reads, strict=True)
        ]

    def _recover_formula_regions(
        self, rgb: np.ndarray, blocks: list[MathCraftBlock], min_text_score: float
    ) -> list[MathCraftBlock]:
        covered: set[int] = set()
        for index, block in enumerate(blocks):
            if index in covered:
                continue
            is_cases = case_prefix(block.text) is not None
            if not is_cases and not (
                has_formula_fraction(block.text)
                or atomic_formula_script(block.text)
                or any(field is not None for _, field in formula_relations(block.text))
            ):
                continue
            expand_case = is_cases and block.kind != "isolated"
            if expand_case:
                # An inline detection can stop before the conditions.
                _, top, _, bottom = box_to_xyxy(block.box)
                band = xyxy_to_box(0, top, rgb.shape[1], bottom)
                if (
                    formula_boxes_ink_coverage(rgb, (band,))
                    < _FORMULA_DOMINANT_MIN_INK_COVERAGE
                ):
                    continue
                expanded = self.structures.repair_formula_conditions(
                    rgb,
                    replace(block, kind="isolated", box=full_image_box(rgb)),
                    min_text_score,
                )
                if expanded is None:
                    crop = crop_ocr_box(rgb, block.box)
                    repaired = self.structures.repair_formula_text_slots(crop, block)
                else:
                    repaired = (
                        self.structures.repair_formula_text_slots(rgb, expanded)
                        or expanded
                    )
            else:
                crop = crop_ocr_box(rgb, block.box)
                repaired = self.structures.repair_formula(crop, block, min_text_score)
            if repaired is None:
                continue
            blocks[index] = repaired
            area = box_area(repaired.box)
            covered.update(
                other_index
                for other_index, other in enumerate(blocks)
                if box_area(other.box) < area * 0.8
                and overlap_ratio(other.box, repaired.box) >= 0.95
            )
        blocks = [block for index, block in enumerate(blocks) if index not in covered]
        blocks = self.structures.recover_text_fractions_after_relation(rgb, blocks)
        return self.boundaries.repair_inline_formula_boundaries(rgb, blocks)

    def _result(
        self,
        formulas: list[MathCraftBlock],
        texts: list[MathCraftBlock],
        image_size: tuple[int, int],
        *,
        native_two_columns: bool | None = None,
    ) -> MixedRecognitionResult:
        formulas, texts = bind_equation_numbers(formulas, texts)
        blocks = resolve_formula_text_conflicts(texts + formulas, image_size=image_size)
        ordered = annotate_blocks(
            blocks, image_size=image_size, native_two_columns=native_two_columns
        )
        return MixedRecognitionResult(
            text=merge_blocks_text(ordered),
            regions=tuple(
                OCRRegion(block.box, block.text, block.score) for block in texts
            ),
            blocks=ordered,
            provider=self._provider.active_provider,
        )


def is_formula_dominant_image(rgb: np.ndarray, boxes: tuple[FormulaBox, ...]) -> bool:
    return (
        bool(boxes)
        and all(box.label == "isolated" for box in boxes)
        and formula_boxes_ink_coverage(rgb, tuple(box.box for box in boxes))
        >= _FORMULA_DOMINANT_MIN_INK_COVERAGE
    )


def _decoded_region(box: FormulaBox, read: tuple[str, float]) -> MathCraftBlock:
    text, score = read
    return MathCraftBlock(
        box.label,
        box.box,
        text,
        min(box.score, score),
        "formula_rec",
        confidence_flags=latex_quality_flags(text),
    )
