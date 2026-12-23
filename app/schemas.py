"""Pydantic 请求模型（DESIGN §8 / API §3.3 / §3.9）。"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt

DefaultEngineLiteral = Literal["auto", "local", "cloud", "demo"]
LanguageLiteral = Literal["auto", "zh", "en", "ja", "ko", "yue"]
LocalModelLiteral = Literal["tiny", "base", "small", "medium", "large-v3"]
StatusLiteral = Literal["queued", "processing", "completed", "failed"]

MaxUploadMb = Annotated[StrictInt, Field(ge=1, le=1024)]


class CloudAsrUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class LlmUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_engine: DefaultEngineLiteral | None = None
    language: LanguageLiteral | None = None
    local_model: LocalModelLiteral | None = None
    cloud_asr: CloudAsrUpdate | None = None
    llm: LlmUpdate | None = None
    max_upload_mb: MaxUploadMb | None = None


class SpeakerRenameItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speaker_id: str
    name: str


class SpeakersPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speakers: list[SpeakerRenameItem] = Field(min_length=1, max_length=2)
