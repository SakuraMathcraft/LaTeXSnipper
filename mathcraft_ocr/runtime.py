from __future__ import annotations

import sys
import traceback
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from .adapters.formula_detector import (
    warmup_formula_detector,
)
from .adapters.formula_recognizer import (
    warmup_formula_recognizer,
)
from .adapters.text_detector import warmup_text_detector
from .adapters.text_recognizer import (
    warmup_pp_text_recognizer,
)
from .cache import (
    ModelCacheState,
    inspect_manifest_roots,
    inspect_model_roots,
    resolve_model_roots,
    resolve_user_models_dir,
)
from .doctor import DoctorReport, run_doctor
from .downloader import download_model_archive
from .error_patterns import looks_like_cuda_runtime_error, looks_like_gpu_provider_error
from .errors import ModelCacheError
from .formula_pipeline import FORMULA_MAX_NEW_TOKENS, FormulaPipeline
from .hardware import choose_rec_batch_num, detect_hardware_info
from .image import load_image_rgb
from .manifest import Manifest, load_manifest
from .mixed_pipeline import MixedPipeline
from .profiles import (
    FORMULA_DETECTOR_ID,
    FORMULA_RECOGNIZER_ID,
    FORMULA_VARIANT_CHOICES,
    PROFILE_MODEL_IDS,
    TEXT_DETECTOR_ID,
    TEXT_RECOGNIZER_ID,
    model_id_for_role,
)
from .protocol import PdfTextLine
from .providers import (
    ProviderInfo,
    ProviderRequest,
    confirm_provider_device,
    detect_providers,
)
from .results import (
    FormulaRecognitionResult,
    MixedRecognitionResult,
)
from .text_pipeline import TextPipeline


@dataclass(frozen=True)
class WarmupComponentStatus:
    model_id: str
    ready: bool
    detail: str = ""
    error_type: str = ""
    traceback: str = ""


@dataclass(frozen=True)
class WarmupPlan:
    profile: str
    required_models: tuple[str, ...]
    model_dirs: dict[str, Path]
    missing_models: tuple[str, ...]
    unsupported_models: tuple[str, ...]
    component_statuses: tuple[WarmupComponentStatus, ...]
    provider_info: ProviderInfo
    ready: bool
    cache_events: tuple[str, ...] = ()


ONNX_WARMUP_HANDLERS = {
    FORMULA_DETECTOR_ID: warmup_formula_detector,
    FORMULA_RECOGNIZER_ID: warmup_formula_recognizer,
    TEXT_DETECTOR_ID: warmup_text_detector,
    TEXT_RECOGNIZER_ID: warmup_pp_text_recognizer,
}


class MathCraftRuntime:
    def __init__(
        self,
        *,
        cache_dir: str | Path | None = None,
        provider_preference: str = "auto",
        providers: Sequence[ProviderRequest] | None = None,
        manifest: Manifest | None = None,
        bundled_models_dir: str | Path | None = None,
        auto_download: bool = True,
        formula_variant: str = "auto",
    ) -> None:
        if formula_variant not in FORMULA_VARIANT_CHOICES:
            raise ValueError(f"Unknown formula variant: {formula_variant}")
        self._formula_variant = formula_variant
        self.cache_dir = resolve_user_models_dir(cache_dir)
        self.bundled_models_dir = (
            Path(bundled_models_dir) if bundled_models_dir else None
        )
        self.model_roots = resolve_model_roots(cache_dir, bundled_models_dir)
        self.provider_preference = provider_preference
        self.providers = tuple(providers) if providers is not None else None
        self.manifest = manifest or load_manifest()
        self.auto_download = auto_download
        self._warmup_cache: dict[str, WarmupPlan] = {}
        self._rec_batch_cache: dict[str, int] = {}
        self._cache_events: list[str] = []

    def _record_cache_event(self, message: str) -> None:
        self._cache_events.append(message)
        print(f"[MATHCRAFT_CACHE] {message}", file=sys.stderr, flush=True)

    def check_models(self, include_optional: bool = True):
        return inspect_manifest_roots(
            self.model_roots, self.manifest, include_optional=include_optional
        )

    def get_runtime_info(self) -> DoctorReport:
        return run_doctor(
            cache_dir=self.cache_dir,
            bundled_models_dir=self.bundled_models_dir,
            manifest=self.manifest,
            provider_preference=self.provider_preference,
            providers=self.providers,
        )

    def doctor(self) -> DoctorReport:
        return self.get_runtime_info()

    def download_models(
        self,
        *,
        model_ids: list[str] | tuple[str, ...] | None = None,
        source_overrides: dict[str, list[str] | tuple[str, ...]] | None = None,
        timeout: float | None = None,
    ) -> list[Path]:
        selected = tuple(model_ids) if model_ids else tuple(self.manifest.models.keys())
        downloaded: list[Path] = []
        for model_id in selected:
            spec = self.manifest.models[model_id]
            downloaded.append(
                download_model_archive(
                    spec,
                    target_root=self.cache_dir,
                    timeout=timeout,
                    source_overrides=source_overrides,
                    progress_callback=self._record_cache_event,
                )
            )
        self.clear_warmup_cache()
        return downloaded

    def _ensure_selected_models(
        self,
        model_ids: tuple[str, ...],
    ) -> dict[str, ModelCacheState]:
        states = {
            model_id: inspect_model_roots(
                self.model_roots, self.manifest.models[model_id]
            )
            for model_id in model_ids
            if model_id in self.manifest.models
        }
        broken_or_missing = [
            model_id for model_id, state in states.items() if not state.complete
        ]
        if not broken_or_missing or not self.auto_download:
            return states

        for model_id in broken_or_missing:
            spec = self.manifest.models[model_id]
            state = states[model_id]
            missing_files = (
                ", ".join(state.missing_files)
                if state.missing_files
                else "unknown files"
            )
            self._record_cache_event(
                f"model {model_id} incomplete under {state.model_dir}; missing: {missing_files}; downloading"
            )
            download_model_archive(
                spec,
                target_root=self.cache_dir,
                timeout=None,
                progress_callback=self._record_cache_event,
            )
            self._record_cache_event(
                f"model {model_id} downloaded to {self.cache_dir / model_id}"
            )
        self.clear_warmup_cache()
        return {
            model_id: inspect_model_roots(
                self.model_roots, self.manifest.models[model_id]
            )
            if model_id in broken_or_missing
            else state
            for model_id, state in states.items()
        }

    def _repair_model_cache(self, model_id: str):
        if not self.auto_download:
            return inspect_model_roots(self.model_roots, self.manifest.models[model_id])
        spec = self.manifest.models[model_id]
        self._record_cache_event(f"model {model_id} failed warmup, redownloading")
        download_model_archive(
            spec,
            target_root=self.cache_dir,
            timeout=None,
            progress_callback=self._record_cache_event,
        )
        self._record_cache_event(
            f"model {model_id} repaired to {self.cache_dir / model_id}"
        )
        self.clear_warmup_cache()
        return inspect_model_roots(self.model_roots, spec)

    @staticmethod
    def _looks_like_broken_model_error(exc: Exception) -> bool:
        text = str(exc).lower()
        if looks_like_cuda_runtime_error(text) or looks_like_gpu_provider_error(text):
            return False
        needles = (
            "missing",
            "not found",
            "no such file",
            "does not exist",
            "invalid protobuf",
            "failed to load model",
            "load model",
        )
        return any(item in text for item in needles)

    def clear_warmup_cache(self) -> None:
        self._warmup_cache.clear()

    def warmup(self, profile: str = "formula") -> WarmupPlan:
        profile_key = profile.strip().lower()
        if profile_key not in PROFILE_MODEL_IDS:
            raise ModelCacheError(f"unsupported warmup profile: {profile}")
        return self._warmup_selected_models(profile_key, PROFILE_MODEL_IDS[profile_key])

    def recognize_formula(
        self,
        image,
        *,
        max_new_tokens: int = FORMULA_MAX_NEW_TOKENS,
    ) -> FormulaRecognitionResult:
        plan = self.warmup("formula")
        if not plan.ready:
            raise ModelCacheError(
                f"formula runtime is not ready: missing={plan.missing_models}, unsupported={plan.unsupported_models}"
            )
        rgb = load_image_rgb(image)
        text, score = self._make_formula_pipeline(plan, max_new_tokens).recognize(rgb)
        return FormulaRecognitionResult(text, score, plan.provider_info.active_provider)

    def recognize_text(
        self,
        image,
        *,
        min_text_score: float = 0.45,
    ) -> MixedRecognitionResult:
        plan = self._warmup_selected_models("text", PROFILE_MODEL_IDS["text"])
        if not plan.ready:
            raise ModelCacheError(
                f"text runtime is not ready: missing={plan.missing_models}, unsupported={plan.unsupported_models}"
            )
        return self._make_text_pipeline(plan).recognize(
            load_image_rgb(image), min_text_score=min_text_score
        )

    def recognize_mixed(
        self,
        image,
        *,
        min_text_score: float = 0.45,
        pdf_text_lines: list[PdfTextLine] | None = None,
        max_formula_new_tokens: int = FORMULA_MAX_NEW_TOKENS,
    ) -> MixedRecognitionResult:
        plan = self._warmup_selected_models(
            "mixed",
            PROFILE_MODEL_IDS["mixed"],
        )
        if not plan.ready:
            raise ModelCacheError(
                f"mixed runtime is not ready: missing={plan.missing_models}, unsupported={plan.unsupported_models}"
            )
        pipeline = MixedPipeline(
            plan.model_dirs[FORMULA_DETECTOR_ID],
            plan.provider_info,
            self._make_formula_pipeline(plan, max_formula_new_tokens),
            self._make_text_pipeline(plan),
        )
        return pipeline.recognize(
            image,
            min_text_score=min_text_score,
            pdf_text_lines=pdf_text_lines,
        )

    def _make_formula_pipeline(
        self, plan: WarmupPlan, max_new_tokens: int
    ) -> FormulaPipeline:
        return FormulaPipeline(
            plan.model_dirs[FORMULA_RECOGNIZER_ID],
            plan.provider_info,
            self._formula_variant,
            max_new_tokens,
        )

    def _make_text_pipeline(self, plan: WarmupPlan) -> TextPipeline:
        return TextPipeline(
            plan.model_dirs[TEXT_DETECTOR_ID],
            plan.model_dirs[TEXT_RECOGNIZER_ID],
            plan.provider_info,
            self._rec_batch_num(plan.provider_info),
        )

    def _warmup_selected_models(
        self,
        profile: str,
        roles: tuple[str, ...],
    ) -> WarmupPlan:
        cached = self._warmup_cache.get(profile)
        if cached and cached.ready:
            return cached

        # Validate before loading a profile, not on every inference using its
        # initialized sessions. Explicit model checks always inspect current bytes.
        self._cache_events = []
        provider_info = detect_providers(
            prefer=self.provider_preference,
            providers=self.providers,
        )
        selected = {
            role: model_id_for_role(
                role, provider_info.active_provider, self._formula_variant
            )
            for role in roles
        }
        model_ids = tuple(selected.values())
        states = self._ensure_selected_models(model_ids)
        model_dirs = {
            role: states[model_id].model_dir
            for role, model_id in selected.items()
            if model_id in states
        }
        missing: list[str] = []
        unsupported: list[str] = []
        component_statuses: list[WarmupComponentStatus] = []
        for role, model_id in selected.items():
            state = states.get(model_id)
            if state is None or not state.complete:
                missing.append(model_id)
                continue
            handler = ONNX_WARMUP_HANDLERS.get(role)
            if (
                handler is not None
                and role == FORMULA_RECOGNIZER_ID
                and self._formula_variant != "auto"
            ):
                handler = partial(handler, model_variant=self._formula_variant)
            if handler is None:
                unsupported.append(model_id)
                component_statuses.append(
                    WarmupComponentStatus(
                        model_id=model_id,
                        ready=False,
                        detail="no ONNX warmup handler registered",
                    )
                )
                continue
            try:
                handler(state.model_dir, provider_info)
                component_statuses.append(
                    WarmupComponentStatus(model_id=model_id, ready=True, detail="ok")
                )
            except Exception as exc:
                if self._looks_like_broken_model_error(exc):
                    try:
                        repaired_state = self._repair_model_cache(model_id)
                        handler(repaired_state.model_dir, provider_info)
                        model_dirs[role] = repaired_state.model_dir
                        component_statuses.append(
                            WarmupComponentStatus(
                                model_id=model_id,
                                ready=True,
                                detail="repaired",
                            )
                        )
                        continue
                    except Exception as repair_exc:
                        exc = repair_exc
                component_statuses.append(
                    WarmupComponentStatus(
                        model_id=model_id,
                        ready=False,
                        detail=str(exc),
                        error_type=type(exc).__name__,
                        traceback="".join(traceback.format_exception(exc)),
                    )
                )
        if any(item.ready for item in component_statuses):
            provider_info = confirm_provider_device(provider_info)
        plan = WarmupPlan(
            profile=profile,
            required_models=model_ids,
            model_dirs=model_dirs,
            missing_models=tuple(missing),
            unsupported_models=tuple(unsupported),
            component_statuses=tuple(component_statuses),
            provider_info=provider_info,
            ready=not missing
            and not unsupported
            and all(item.ready for item in component_statuses),
            cache_events=tuple(self._cache_events),
        )
        if plan.ready:
            self._warmup_cache[profile] = plan
        return plan

    def _rec_batch_num(self, provider_info: ProviderInfo) -> int:
        key = "|".join(
            (
                str(provider_info.device or ""),
                str(provider_info.active_provider or ""),
                str(provider_info.device_id),
                str(provider_info.device_uuid or ""),
                str(provider_info.gpu_runtime_ok),
            )
        )
        cached = self._rec_batch_cache.get(key)
        if cached:
            return cached
        batch = choose_rec_batch_num(provider_info, detect_hardware_info(provider_info))
        self._rec_batch_cache[key] = batch
        return batch
