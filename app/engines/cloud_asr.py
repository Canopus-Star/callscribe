"""云端 ASR 引擎：OpenAI 兼容 /audio/transcriptions（DESIGN §7.6）。"""

from __future__ import annotations

from typing import Callable

import httpx

from ..errors import AppError
from .base import (
    AppSettings,
    EngineStatus,
    RawSegment,
    TranscribeRequest,
    TranscribeResult,
)

_TIMEOUT = httpx.Timeout(120.0, connect=10.0)


def _short_body(text: str, api_key: str) -> str:
    """截断响应体用于错误消息：去换行、去密钥、≤200 字符。"""
    cleaned = (text or "").replace("\r", " ").replace("\n", " ")
    if api_key:
        cleaned = cleaned.replace(api_key, "***")
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > 200:
        cleaned = cleaned[:200] + "…"
    return cleaned


class CloudAsrEngine:
    """OpenAI 兼容云端语音转写引擎（每个声道单独调用一次）。"""

    name = "cloud"

    def status(self, settings: AppSettings) -> EngineStatus:
        if settings.cloud_asr_configured():
            return EngineStatus(
                available=True,
                reason=None,
                message=f"云端 ASR 已配置（{settings.cloud_asr_base_url}，模型 {settings.cloud_asr_model}）",
                hint=None,
            )
        return EngineStatus(
            available=False,
            reason="NOT_CONFIGURED",
            message="云端 ASR 尚未配置（需要 Base URL、API Key 与模型名）",
            hint="在「设置 → 云端 ASR」中填写 OpenAI 兼容服务的 Base URL、API Key 与模型名后保存。",
        )

    def transcribe(
        self,
        req: TranscribeRequest,
        progress_cb: Callable[[int], None],
    ) -> TranscribeResult:
        settings = req.settings
        base_url = settings.cloud_asr_base_url.rstrip("/")
        url = f"{base_url}/audio/transcriptions"
        api_key = settings.cloud_asr_api_key
        model = settings.cloud_asr_model
        tracks = req.tracks or []
        duration_sec = max(0.0, req.audio_info.duration_ms / 1000.0)

        segments: list[RawSegment] = []
        result_language: str | None = None
        n_tracks = max(1, len(tracks))
        headers = {"Authorization": f"Bearer {api_key}"}

        for t_index, (speaker_id, _role, wav_path) in enumerate(tracks):
            channel = 0 if speaker_id == "spk0" else 1
            progress_cb(0)
            try:
                wav_bytes = wav_path.read_bytes()
            except OSError as exc:
                raise AppError("CLOUD_ASR_ERROR", f"云端 ASR 调用失败：读取音频失败（{type(exc).__name__}）")
            data: dict[str, str] = {"model": model, "response_format": "verbose_json"}
            if req.language != "auto":
                data["language"] = req.language
            files = {"file": ("audio.wav", wav_bytes, "audio/wav")}
            try:
                with httpx.Client(timeout=_TIMEOUT) as client:
                    resp = client.post(url, headers=headers, data=data, files=files)
            except httpx.TimeoutException as exc:
                raise AppError("CLOUD_ASR_ERROR", f"云端 ASR 调用失败：请求超时（{type(exc).__name__}）")
            except httpx.HTTPError as exc:
                raise AppError("CLOUD_ASR_ERROR", f"云端 ASR 调用失败：{type(exc).__name__}")
            except Exception as exc:
                raise AppError("CLOUD_ASR_ERROR", f"云端 ASR 调用失败：{type(exc).__name__}")

            if resp.status_code < 200 or resp.status_code >= 300:
                body = _short_body(resp.text, api_key)
                message = f"云端 ASR 调用失败：HTTP {resp.status_code}"
                if body:
                    message = f"{message}；{body}"
                raise AppError("CLOUD_ASR_ERROR", message)

            try:
                payload = resp.json()
            except Exception:
                raise AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：响应不是合法 JSON")
            if not isinstance(payload, dict):
                raise AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：响应格式无法解析")

            if result_language is None:
                if req.language == "auto":
                    resp_lang = payload.get("language")
                    result_language = str(resp_lang) if isinstance(resp_lang, str) and resp_lang.strip() else "auto"
                else:
                    result_language = req.language

            raw_segments = payload.get("segments")
            if isinstance(raw_segments, list) and len(raw_segments) > 0:
                for item in raw_segments:
                    if not isinstance(item, dict):
                        raise AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：响应 segments 格式无法解析")
                    text = item.get("text")
                    if not isinstance(text, str):
                        raise AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：响应 segments 缺少 text 字段")
                    if not text.strip():
                        continue
                    try:
                        start = float(item.get("start", 0.0))
                        end = float(item.get("end", start))
                    except (TypeError, ValueError):
                        raise AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：响应 segments 时间字段无法解析")
                    segments.append(
                        RawSegment(
                            start=start,
                            end=end,
                            text=text.strip(),
                            channel=channel,
                            speaker_id=speaker_id,
                        )
                    )
            else:
                text = payload.get("text")
                if not isinstance(text, str) or not text.strip():
                    raise AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：响应缺少 text 或 segments 字段")
                segments.append(
                    RawSegment(
                        start=0.0,
                        end=duration_sec,
                        text=text.strip(),
                        channel=channel,
                        speaker_id=speaker_id,
                    )
                )
            progress_cb(100)

        if result_language is None:
            result_language = req.language if req.language != "auto" else "auto"
        return TranscribeResult(engine="cloud", language=result_language, segments=segments, raw=None)
