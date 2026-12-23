"""音频探测与转码（DESIGN §6.3 / §6.4）。

- WAV 优先走 stdlib `wave`；失败则走 imageio-ffmpeg 自带的 ffmpeg 二进制。
- 转码：双声道 → ch0.wav / ch1.wav；单声道 → mono.wav（均 16 kHz 单声道 pcm_s16le）。
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path
from typing import Any

from ..errors import AppError
from ..engines.base import AudioInfo

FFMPEG_MISSING_MSG = "未找到可用的 ffmpeg（imageio-ffmpeg 不可用），无法处理该音频格式。请重新安装依赖后重试"
UNSUPPORTED_AUDIO_MSG = "音频文件无法解析，请确认文件完整且为受支持的音频格式"

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_HZ_RE = re.compile(r"(\d+)\s*Hz,\s*([^\n]+)")

_FFMPEG_CACHE: dict[str, Any] | None = None


def _creationflags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def reset_ffmpeg_cache() -> None:
    """清除 ffmpeg 探测缓存（测试/调试用）。"""
    global _FFMPEG_CACHE
    _FFMPEG_CACHE = None


def _run_ffmpeg(args: list[str], timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_creationflags(),
        )
    except subprocess.TimeoutExpired:
        raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
    except (FileNotFoundError, PermissionError, OSError):
        raise AppError("FFMPEG_MISSING", FFMPEG_MISSING_MSG)


def _get_ffmpeg_exe() -> str:
    """获取 imageio-ffmpeg 的 ffmpeg 可执行文件路径；不可用 → FFMPEG_MISSING。"""
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise AppError("FFMPEG_MISSING", FFMPEG_MISSING_MSG)
    if not exe or not Path(exe).exists():
        raise AppError("FFMPEG_MISSING", FFMPEG_MISSING_MSG)
    return str(exe)


def ffmpeg_available() -> dict[str, Any]:
    """{available, source, version, path}；版本通过 `ffmpeg -version` 首行解析并缓存。"""
    global _FFMPEG_CACHE
    if _FFMPEG_CACHE is not None:
        return dict(_FFMPEG_CACHE)
    info: dict[str, Any] = {"available": False, "source": "none", "version": None, "path": None}
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        exe = None
    if exe and Path(exe).exists():
        version: str | None = None
        try:
            res = subprocess.run(
                [str(exe), "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                creationflags=_creationflags(),
            )
            first_line = ""
            if res.stdout:
                lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
                first_line = lines[0].strip() if lines else ""
            elif res.stderr:
                lines = [ln for ln in res.stderr.splitlines() if ln.strip()]
                first_line = lines[0].strip() if lines else ""
            match = re.search(r"ffmpeg version\s+(\S+)", first_line)
            version = match.group(1) if match else (first_line[:40] or None)
        except Exception:
            version = None
        info = {"available": True, "source": "imageio-ffmpeg", "version": version, "path": str(exe)}
    _FFMPEG_CACHE = info
    return dict(info)


def _parse_duration_seconds(text: str) -> float | None:
    match = _DURATION_RE.search(text)
    if not match:
        return None
    hours = int(match.group(1))
    minutes = int(match.group(2))
    seconds = float(match.group(3))
    return hours * 3600.0 + minutes * 60.0 + seconds


def _channels_from_layout(layout: str) -> int:
    low = layout.strip().lower()
    if "mono" in low:
        return 1
    if "stereo" in low:
        return 2
    match = re.match(r"(\d+)\s*channels", low)
    if match:
        return int(match.group(1))
    if re.match(r"^\d+\.\d+", low):  # 5.1 / 7.1 等多声道布局：只取前两声道
        return 2
    return 1


def _probe_with_ffmpeg(path: Path) -> AudioInfo:
    exe = _get_ffmpeg_exe()
    result = _run_ffmpeg([exe, "-hide_banner", "-i", str(path)], timeout=60.0)
    stderr = result.stderr or ""
    duration = _parse_duration_seconds(stderr)
    audio_line = ""
    for line in stderr.splitlines():
        if "Audio:" in line:
            audio_line = line
            break
    if not audio_line or duration is None:
        raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
    hz_match = _HZ_RE.search(audio_line)
    if not hz_match:
        raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
    sample_rate = int(hz_match.group(1))
    tail = hz_match.group(2)
    layout = tail.split(",")[0].strip()
    channels = _channels_from_layout(layout)
    duration_ms = int(round(duration * 1000))
    if channels <= 0 or sample_rate <= 0 or duration_ms <= 0:
        raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
    audio_mode = "dual" if channels >= 2 else "mono"
    return AudioInfo(duration_ms=duration_ms, channels=channels, sample_rate=sample_rate, audio_mode=audio_mode)


def probe(path: str | Path, ext: str) -> AudioInfo:
    """探测音频元信息（DESIGN §6.3）。失败抛 AppError(UNSUPPORTED_AUDIO / FFMPEG_MISSING)。"""
    path = Path(path)
    ext = (ext or "").lower()
    if ext == ".wav":
        try:
            with wave.open(str(path), "rb") as wav:
                channels = wav.getnchannels()
                sample_rate = wav.getframerate()
                nframes = wav.getnframes()
        except (wave.Error, EOFError, ValueError, OSError) as exc:
            if isinstance(exc, FileNotFoundError):
                raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
            # 浮点 WAV、损坏文件等 → 转入 ffmpeg 路径
        else:
            if channels <= 0 or sample_rate <= 0:
                raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
            duration_ms = int(math.floor(nframes * 1000 / sample_rate))
            if duration_ms <= 0:
                raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
            return AudioInfo(
                duration_ms=duration_ms,
                channels=channels,
                sample_rate=sample_rate,
                audio_mode="dual" if channels >= 2 else "mono",
            )
    return _probe_with_ffmpeg(path)


def extract_tracks(input_path: str | Path, info: AudioInfo, work_dir: str | Path) -> list[tuple[str, str, Path]]:
    """按声道拆分/转码为 16 kHz 单声道 PCM WAV（DESIGN §6.4）。

    返回 [(speaker_id, role, wav_path)]，按声道升序。
    """
    input_path = Path(input_path)
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    exe = _get_ffmpeg_exe()

    if info.audio_mode == "dual":
        ch0 = work_dir / "ch0.wav"
        ch1 = work_dir / "ch1.wav"
        args = [
            exe,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(input_path),
            "-filter_complex",
            "[0:a]pan=mono|c0=c0[a0];[0:a]pan=mono|c0=c1[a1]",
            "-map",
            "[a0]",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(ch0),
            "-map",
            "[a1]",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            str(ch1),
        ]
        result = _run_ffmpeg(args, timeout=300.0)
        if result.returncode != 0 or not ch0.is_file() or not ch1.is_file():
            raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
        return [("spk0", "agent", ch0), ("spk1", "customer", ch1)]

    mono = work_dir / "mono.wav"
    args = [
        exe,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(input_path),
        "-vn",
        "-ar",
        "16000",
        "-ac",
        "1",
        "-c:a",
        "pcm_s16le",
        str(mono),
    ]
    result = _run_ffmpeg(args, timeout=300.0)
    if result.returncode != 0 or not mono.is_file():
        raise AppError("UNSUPPORTED_AUDIO", UNSUPPORTED_AUDIO_MSG)
    return [("spk0", "speaker", mono)]


def remove_work_dir(data_dir: str | Path, job_id: str) -> None:
    """清理 work/{job_id}/（忽略不存在与错误）。"""
    target = Path(data_dir) / "work" / job_id
    shutil.rmtree(target, ignore_errors=True)


def remove_upload_dir(data_dir: str | Path, job_id: str) -> None:
    """清理 uploads/{job_id}/（忽略不存在与错误）。"""
    target = Path(data_dir) / "uploads" / job_id
    shutil.rmtree(target, ignore_errors=True)
