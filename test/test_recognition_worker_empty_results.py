from __future__ import annotations

import fitz
import pytest
from PIL import Image

from recognition.error_messages import (
    EMPTY_RESULT_MESSAGE,
    recognition_error_code_message,
)
from recognition.jobs import RecognitionJobCoordinator
from recognition.workers import PdfPredictWorker, PredictionWorker


class _EmptyResultWrapper:
    def predict_result(self, _image, model_name: str = "mathcraft"):
        return {
            "text": "",
            "score": 0.0,
            "mode": "formula",
            "model": model_name,
            "empty_reason": "empty_image",
        }


class _MixedEmptyResultWrapper:
    def predict_result(self, _image, model_name: str = "mathcraft_mixed"):
        return {
            "text": "",
            "mode": "mixed",
            "model": model_name,
            "empty_reason": "empty_image",
        }


class _TextEmptyResultWrapper:
    def predict_result(self, _image, model_name: str = "mathcraft_text"):
        return {
            "text": "",
            "mode": "text",
            "model": model_name,
            "empty_reason": "empty_image",
        }


@pytest.mark.parametrize(
    ("wrapper", "model_name", "expected"),
    (
        (_EmptyResultWrapper(), "mathcraft", "未识别到公式内容"),
        (_TextEmptyResultWrapper(), "mathcraft_text", "未识别到文本内容"),
        (_MixedEmptyResultWrapper(), "mathcraft_mixed", "未检测到可识别内容"),
    ),
)
def test_coordinator_preserves_empty_result_classification(
    wrapper, model_name: str, expected: str
) -> None:
    coordinator = RecognitionJobCoordinator(wrapper)
    worker = PredictionWorker(
        coordinator,
        Image.new("RGB", (32, 16), "white"),
        model_name,
    )
    finished: list[str] = []
    failed: list[str] = []
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    try:
        worker.run()
    finally:
        coordinator.stop()

    assert finished == []
    assert failed == [expected]


def test_cancel_during_submission_is_delivered_before_wait():
    from types import SimpleNamespace

    from recognition.error_messages import CANCELED_WORKER_MESSAGE

    canceled = []
    finished = []
    failed = []

    def submit(*args, **kwargs):
        worker.cancel()
        return {"id": "job-1"}

    def wait(*args, **kwargs):
        assert canceled == [("job-1", "desktop-ui")]
        return {"state": "canceled"}

    coordinator = SimpleNamespace(
        submit=submit,
        cancel=lambda job_id, *, principal_id: canceled.append((job_id, principal_id)),
        wait=wait,
    )
    worker = PredictionWorker(
        coordinator, Image.new("RGB", (32, 16), "white"), "mathcraft"
    )
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    worker.run()

    assert finished == []
    assert failed == [CANCELED_WORKER_MESSAGE]


def _make_test_pdf(path, *pages):
    with fitz.open() as doc:
        for page_type in pages:
            page = doc.new_page(width=144, height=144)
            if page_type:
                page.draw_rect(fitz.Rect(36, 36, 108, 108), fill=page_type)
        doc.save(path)


class _PagePredictor:
    def predict_result(self, image, *, model_name):
        red, green, blue = image.getpixel((image.width // 2, image.height // 2))
        if red == green == blue == 255:
            return {"text": "", "empty_reason": "empty_image"}
        if blue:
            raise RuntimeError("Inference failure")
        return {"text": "First paragraph." if red else "Later paragraph."}


@pytest.mark.parametrize("mode", ["mathcraft", "mathcraft_text", "mathcraft_mixed"])
def test_pdf_skips_blank_pages_and_processes_later_pages(tmp_path, mode):
    path = tmp_path / "with-blank-pages.pdf"
    _make_test_pdf(path, None, (1, 0, 0), None, (0, 1, 0), None)
    finished, failed, progress = _run_pdf(path, [0, 1, 2, 3, 4], mode)
    assert failed == []
    assert len(finished) == 1
    assert finished[0].index("First paragraph.") < finished[0].index("Later paragraph.")
    assert progress == [(i, 5) for i in range(1, 6)]


def test_pdf_reports_empty_after_visiting_all_selected_pages(tmp_path):
    path = tmp_path / "empty.pdf"
    _make_test_pdf(path, None, None)
    finished, failed, progress = _run_pdf(path, [0, 1], "mathcraft_mixed")
    assert finished == []
    assert failed == [EMPTY_RESULT_MESSAGE]
    assert progress == [(1, 2), (2, 2)]


def test_pdf_reports_inference_error_after_a_blank_page(tmp_path):
    path = tmp_path / "failed.pdf"
    _make_test_pdf(path, None, (0, 0, 1), (0, 1, 0))
    finished, failed, progress = _run_pdf(path, [0, 1, 2], "mathcraft_mixed")
    assert finished == []
    assert failed == [recognition_error_code_message("internal_error")]
    assert progress == [(1, 3)]


def _run_pdf(path, indices, mode):
    coordinator = RecognitionJobCoordinator(_PagePredictor())
    worker = PdfPredictWorker(coordinator, str(path), indices, mode, "markdown", dpi=72)
    finished, failed, progress = [], [], []
    worker.finished.connect(finished.append)
    worker.failed.connect(failed.append)
    worker.progress.connect(lambda current, total: progress.append((current, total)))
    try:
        worker.run()
    finally:
        coordinator.stop()
    return finished, failed, progress
