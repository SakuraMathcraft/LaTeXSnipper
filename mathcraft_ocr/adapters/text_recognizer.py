from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import cast

import numpy as np
from rapidocr import EngineType, LangRec, ModelType, OCRVersion
from rapidocr.ch_ppocr_rec import TextRecInput, TextRecognizer
from rapidocr.ch_ppocr_rec.typings import TextRecOutput, WordInfo
from rapidocr.utils.typings import TaskType

from ..providers import ProviderInfo
from .common import create_session

logging.getLogger("RapidOCR").setLevel(logging.WARNING)


class _Config(dict):
    def __init__(self, *args, **kwargs):
        super().__init__()
        data = dict(*args, **kwargs)
        for key, value in data.items():
            if isinstance(value, dict):
                value = _Config(value)
            self[key] = value

    def __getattr__(self, name):
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def __setattr__(self, name, value):
        self[name] = value


def warmup_pp_text_recognizer(model_dir: str | Path, provider_info) -> None:
    recognizer = _create_pp_text_recognizer(Path(model_dir), provider_info)
    recognizer.rec_batch_num = 1


def recognize_pp_text_lines(
    images_bgr: list[np.ndarray],
    model_dir: str | Path,
    provider_info,
    *,
    rec_batch_num: int | None = None,
) -> list[tuple[str, float]]:
    if not images_bgr:
        return []
    output = _recognize_lines(images_bgr, model_dir, provider_info, rec_batch_num)
    assert output.txts is not None and output.scores is not None
    return [
        (str(text), float(score))
        for text, score in zip(output.txts, output.scores, strict=False)
    ]


@dataclass(frozen=True)
class PositionedWord:
    text: str
    start: float
    end: float
    score: float


PositionedText = tuple[PositionedWord, ...]


def recognize_positioned_text(
    images_bgr: list[np.ndarray],
    model_dir: str | Path,
    provider_info: ProviderInfo,
    *,
    rec_batch_num: int,
    characters: bool = False,
) -> list[PositionedText]:
    output = _recognize_lines(
        images_bgr, model_dir, provider_info, rec_batch_num, return_word_box=True
    )
    assert output.txts is not None
    result = []
    for text, info, image in zip(
        output.txts,
        cast("tuple[WordInfo, ...]", output.word_results),
        images_bgr,
        strict=True,
    ):
        width = image.shape[1]
        scale = width / max(1.0, info.line_txt_len)
        words: list[PositionedWord] = []
        offset = 0
        for chars, cols in zip(info.words, info.word_cols, strict=True):
            word = "".join(chars)
            index = text.find(word, offset)
            if index < 0:
                break
            offset = index + len(word)
            start = (cols[0] + 0.5) * scale
            # CTC can emit tokens in the batch padding after the image.
            if start >= width:
                break
            confidences = info.confs[index:offset]
            if characters:
                words.extend(
                    PositionedWord(char, x, x, confidence)
                    for char, col, confidence in zip(
                        chars, cols, confidences, strict=False
                    )
                    if (x := (col + 0.5) * scale) < width
                )
                continue
            confidence = sum(confidences) / len(confidences) if confidences else 0.0
            words.append(
                PositionedWord(word, start, (cols[-1] + 0.5) * scale, confidence)
            )
        result.append(tuple(words))
    return result


def _recognize_lines(
    images_bgr: list[np.ndarray],
    model_dir: str | Path,
    provider_info: ProviderInfo,
    rec_batch_num: int | None,
    *,
    return_word_box: bool = False,
) -> TextRecOutput:
    recognizer = _create_pp_text_recognizer(Path(model_dir), provider_info)
    max_batch = max(1, int(rec_batch_num or 6))
    recognizer.rec_batch_num = min(max(len(images_bgr), 1), max_batch)
    return recognizer(TextRecInput(img=images_bgr, return_word_box=return_word_box))


def _create_pp_text_recognizer(model_dir: Path, provider_info) -> TextRecognizer:
    model_dir = model_dir.resolve()
    return _create_pp_text_recognizer_cached(str(model_dir), provider_info)


@lru_cache(maxsize=8)
def _create_pp_text_recognizer_cached(
    model_path_text: str,
    provider_info: ProviderInfo,
) -> TextRecognizer:
    model_dir = Path(model_path_text)
    model_candidates = sorted(model_dir.glob("**/*rec*.onnx"))
    if not model_candidates:
        raise FileNotFoundError(
            f"no PP-OCR recognizer onnx file found under {model_dir}"
        )
    model_path = model_candidates[0]
    dict_path = _find_pp_vocab(model_dir)
    if dict_path is None:
        raise FileNotFoundError(f"missing PP-OCR vocabulary under {model_dir}")
    model_name = model_path.name
    is_server = "server" in model_name or "server" in model_dir.name
    is_v5 = "v5" in model_name or "v5" in model_dir.name
    is_english = dict_path.name == "en_dict.txt"
    session = create_session(model_path, provider_info)
    config = _Config(
        {
            "engine_type": EngineType.ONNXRUNTIME,
            "lang_type": LangRec.EN if is_english else LangRec.CH,
            "model_type": ModelType.SERVER if is_server else ModelType.MOBILE,
            "ocr_version": OCRVersion.PPOCRV5 if is_v5 else OCRVersion.PPOCRV4,
            "task_type": TaskType.REC,
            "model_path": str(model_path),
            "model_dir": None,
            "rec_keys_path": str(dict_path),
            "rec_img_shape": [3, 48, 320],
            "rec_batch_num": 6,
            "font_path": None,
            "session": session,
            "engine_cfg": {},
        }
    )
    return TextRecognizer(config)


def clear_text_recognizer_cache() -> None:
    _create_pp_text_recognizer_cached.cache_clear()


def _find_pp_vocab(model_dir: Path) -> Path | None:
    candidate = model_dir / "ppocrv5_keys.txt"
    return candidate if candidate.is_file() else None
