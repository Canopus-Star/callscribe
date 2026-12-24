"""本地 faster-whisper 引擎的纯 Python 辅助函数测试（不加载模型、不依赖 faster-whisper 包）。

覆盖 2026-12-24 的修复：音频自行解码（不依赖 PyAV）、VAD 自动开关、zh 初始提示。
"""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest

from app.engines import local_whisper as lw

numpy = pytest.importorskip("numpy", reason="本地引擎音频解码依赖 numpy")


def _write_wav(path: Path, *, channels: int, rate: int, seconds: float = 0.5) -> Path:
    frames = int(rate * seconds)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        data = bytearray()
        for i in range(frames):
            value = int(16000 * math.sin(2 * math.pi * 440 * i / rate))
            for _ in range(channels):
                data += struct.pack("<h", value)
        wf.writeframes(bytes(data))
    return path


def test_decode_audio_wave_fast_path(tmp_path: Path) -> None:
    wav = _write_wav(tmp_path / "mono16k.wav", channels=1, rate=16000, seconds=0.5)
    audio = lw._decode_audio(str(wav))
    assert audio.dtype == numpy.float32
    assert audio.ndim == 1
    assert audio.size == 8000
    assert float(numpy.max(numpy.abs(audio))) <= 1.0
    assert float(numpy.max(numpy.abs(audio))) > 0.2


def test_decode_audio_ffmpeg_fallback_resamples(tmp_path: Path) -> None:
    from app.services import audio as audio_service

    if not audio_service.ffmpeg_available().get("available"):
        pytest.skip("ffmpeg（imageio-ffmpeg）不可用，跳过重采样回退测试")
    wav = _write_wav(tmp_path / "stereo44k.wav", channels=2, rate=44100, seconds=0.5)
    audio = lw._decode_audio(str(wav))
    assert audio.dtype == numpy.float32
    assert audio.ndim == 1
    # 0.5s 音频重采样到 16 kHz 单声道后约 8000 个采样点（允许编解码边界误差）
    assert 7600 <= audio.size <= 8400


def test_decode_audio_rejects_non_audio(tmp_path: Path) -> None:
    bogus = tmp_path / "not-audio.wav"
    bogus.write_bytes(b"this is not a wav file at all")
    with pytest.raises(Exception):
        lw._decode_audio(str(bogus))


def test_vad_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CALLSCRIBE_WHISPER_VAD", "0")
    assert lw._vad_enabled() is False
    monkeypatch.setenv("CALLSCRIBE_WHISPER_VAD", "1")
    assert lw._vad_enabled() is True
    monkeypatch.setenv("CALLSCRIBE_WHISPER_VAD", "off")
    assert lw._vad_enabled() is False


def test_vad_auto_probe_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CALLSCRIBE_WHISPER_VAD", raising=False)
    calls = {"n": 0}

    def fake_probe() -> bool:
        calls["n"] += 1
        return False

    monkeypatch.setattr(lw, "_probe_onnxruntime", fake_probe)
    lw.reset_import_cache()
    assert lw._vad_enabled() is False
    assert lw._vad_enabled() is False
    assert calls["n"] == 1
    lw.reset_import_cache()


def test_initial_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CALLSCRIBE_WHISPER_INITIAL_PROMPT", raising=False)
    assert lw._initial_prompt("zh") == lw.DEFAULT_ZH_PROMPT
    assert lw._initial_prompt("en") is None
    assert lw._initial_prompt(None) is None
    monkeypatch.setenv("CALLSCRIBE_WHISPER_INITIAL_PROMPT", "  ")
    assert lw._initial_prompt("zh") is None
    monkeypatch.setenv("CALLSCRIBE_WHISPER_INITIAL_PROMPT", "自定义提示")
    assert lw._initial_prompt("en") == "自定义提示"


def test_reset_import_cache_clears_vad_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CALLSCRIBE_WHISPER_VAD", raising=False)
    monkeypatch.setattr(lw, "_probe_onnxruntime", lambda: True)
    lw.reset_import_cache()
    assert lw._vad_enabled() is True
    monkeypatch.setattr(lw, "_probe_onnxruntime", lambda: False)
    lw.reset_import_cache()
    assert lw._vad_enabled() is False
