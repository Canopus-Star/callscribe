"""引擎抽象数据结构与 Protocol（DESIGN §7.1）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol


@dataclass
class AppSettings:
    """内部使用的完整设置（含 API Key 明文；绝不直接序列化给客户端）。"""

    default_engine: str = "auto"
    language: str = "auto"
    local_model: str = "small"
    cloud_asr_base_url: str = ""
    cloud_asr_api_key: str = field(default="", repr=False)
    cloud_asr_model: str = "whisper-1"
    llm_enabled: bool = False
    llm_base_url: str = ""
    llm_api_key: str = field(default="", repr=False)
    llm_model: str = "gpt-4o-mini"
    max_upload_mb: int = 200
    updated_at: str = ""
    data_dir: Path = field(default=Path("."), repr=False)

    # --- 派生判断（DESIGN §7.2 / §7.7） ---
    def cloud_asr_configured(self) -> bool:
        return bool(
            self.cloud_asr_base_url.strip()
            and self.cloud_asr_api_key
            and self.cloud_asr_model.strip()
        )

    def llm_configured(self) -> bool:
        return bool(self.llm_base_url.strip() and self.llm_api_key and self.llm_model.strip())


@dataclass
class AudioInfo:
    duration_ms: int
    channels: int
    sample_rate: int
    audio_mode: str  # "dual" | "mono"


@dataclass
class RawSegment:
    start: float  # 秒
    end: float  # 秒
    text: str
    channel: int  # 0 或 1
    speaker_id: str  # "spk0" | "spk1"


@dataclass
class TranscribeRequest:
    job_id: str
    audio_path: Path  # 原始上传文件
    work_dir: Path  # work/{job_id}/
    audio_info: AudioInfo
    tracks: list[tuple[str, str, Path]]  # [(speaker_id, role, wav_path)]，按声道升序；demo 可为空
    language: str  # "auto" | zh | en | ja | ko | yue
    model: str  # 本地模型名 或 云端模型名
    settings: AppSettings = field(repr=False)


@dataclass
class TranscribeResult:
    engine: str  # "local" | "cloud" | "demo"
    language: str  # 生效语言（demo 固定 "zh"）
    segments: list[RawSegment]
    raw: dict | None = None


@dataclass
class EngineStatus:
    available: bool
    reason: str | None  # NOT_INSTALLED | MODEL_MISSING | NOT_CONFIGURED | IMPORT_ERROR | None
    message: str  # 中文一句话
    hint: str | None  # 启用指引（命令/步骤），可用时可为 None


class ASREngine(Protocol):
    name: str

    def status(self, settings: AppSettings) -> EngineStatus: ...

    def transcribe(
        self,
        req: TranscribeRequest,
        progress_cb: Callable[[int], None],
    ) -> TranscribeResult: ...
