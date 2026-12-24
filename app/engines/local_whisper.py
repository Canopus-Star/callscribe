"""本地 faster-whisper 引擎（可选依赖，惰性导入；DESIGN §7.2 / §7.5）。

模块被 import 时不会加载 faster-whisper、不会下载模型。
下载模型 CLI：
    .venv\\Scripts\\python.exe -m app.engines.local_whisper --download-model small

实现要点（2026-12-24 修复）：
- 音频由本模块自行解码为 16 kHz 单声道 float32 数组（优先 stdlib `wave`，其次
  imageio-ffmpeg 的 ffmpeg，最后才回退到 faster-whisper 自带的 PyAV 解码），
  因此不依赖 PyAV 版本兼容。
- VAD（Silero，基于 onnxruntime）默认「自动」：在**子进程**里探测 onnxruntime 能否导入，
  不可用时自动关闭 VAD，避免把整个服务进程带崩。可用环境变量 CALLSCRIBE_WHISPER_VAD=0/1 强制。
- 语言为 zh 时附带简体中文初始提示，降低繁体/无标点输出；可用 CALLSCRIBE_WHISPER_INITIAL_PROMPT 覆盖
  （设为空串即关闭）。
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import wave
from pathlib import Path
from typing import Callable

from .. import config
from ..errors import AppError
from .base import (
    AppSettings,
    EngineStatus,
    RawSegment,
    TranscribeRequest,
    TranscribeResult,
)

# 依赖探测缓存：None = 尚未探测；True = 可导入；False = 不可导入
_IMPORT_STATE: bool | None = None
_IMPORT_ERROR: str = ""

# VAD 可用性缓存（onnxruntime 能否导入；在子进程中探测，避免原生崩溃影响主进程）
_VAD_STATE: bool | None = None

DEFAULT_ZH_PROMPT = "以下是普通话通话录音，使用简体中文。"

DOWNLOADABLE_MODELS: tuple[str, ...] = config.LOCAL_MODEL_VALUES


def _probe_onnxruntime() -> bool:
    """在子进程中探测 onnxruntime 能否导入（崩溃/导入失败都视为不可用）。"""
    try:
        import importlib.util

        if importlib.util.find_spec("onnxruntime") is None:
            return False
    except Exception:
        return False
    try:
        proc = subprocess.run(
            [sys.executable, "-c", "import onnxruntime"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
        )
        return proc.returncode == 0
    except Exception:
        return False


def _vad_enabled() -> bool:
    """VAD 开关：CALLSCRIBE_WHISPER_VAD=0/1 强制；否则按 onnxruntime 可用性自动决定。"""
    global _VAD_STATE
    env = os.environ.get("CALLSCRIBE_WHISPER_VAD", "").strip().lower()
    if env in ("0", "false", "off", "no"):
        return False
    if env in ("1", "true", "on", "yes"):
        return True
    if _VAD_STATE is None:
        _VAD_STATE = _probe_onnxruntime()
    return _VAD_STATE


def _initial_prompt(language: str | None) -> str | None:
    """语言为 zh 时的初始提示；CALLSCRIBE_WHISPER_INITIAL_PROMPT 可覆盖（空串=关闭）。"""
    env = os.environ.get("CALLSCRIBE_WHISPER_INITIAL_PROMPT")
    if env is not None:
        env = env.strip()
        return env or None
    return DEFAULT_ZH_PROMPT if language == "zh" else None


def _decode_audio(path: str):
    """把音频文件解码为 16 kHz 单声道 float32 numpy 数组。

    顺序：stdlib wave（16-bit PCM / 单声道 / 16 kHz，流水线产物即为此格式）→ ffmpeg（imageio-ffmpeg）
    → faster-whisper 自带的 PyAV 解码（最后回退）。不依赖 PyAV 版本兼容。
    """
    import numpy as np

    # 1) stdlib wave 快路径
    try:
        with wave.open(path, "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            rate = wf.getframerate()
            frames = wf.getnframes()
            if sampwidth == 2 and rate == 16000 and channels == 1 and frames > 0:
                raw = wf.readframes(frames)
                audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if audio.size:
                    return np.ascontiguousarray(audio)
    except (wave.Error, OSError, ValueError):
        pass

    # 2) ffmpeg（imageio-ffmpeg 自带二进制）
    try:
        from ..services import audio as audio_service

        exe = audio_service._get_ffmpeg_exe()  # noqa: SLF001 - 复用统一的 ffmpeg 解析
    except Exception:
        exe = None
    if exe:
        cmd = [str(exe), "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
        try:
            proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600)
        except Exception as exc:  # pragma: no cover - 依赖外部进程
            raise AppError("LOCAL_ASR_ERROR", f"音频解码失败：{_short_reason(exc)}") from exc
        if proc.returncode == 0 and proc.stdout:
            audio = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
            if audio.size:
                return np.ascontiguousarray(audio)

    # 3) PyAV 回退（faster-whisper 自带）
    from faster_whisper.audio import decode_audio  # 惰性导入

    return np.ascontiguousarray(decode_audio(str(path), sampling_rate=16000))


def _probe_import() -> bool:
    """惰性探测 faster_whisper 是否可导入（结果缓存；不加载模型、不联网）。"""
    global _IMPORT_STATE, _IMPORT_ERROR
    if _IMPORT_STATE is not None:
        return _IMPORT_STATE
    try:
        import faster_whisper  # noqa: F401
    except Exception as exc:  # ImportError 或依赖缺失引发的任何异常
        _IMPORT_STATE = False
        _IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
    else:
        _IMPORT_STATE = True
        _IMPORT_ERROR = ""
    return _IMPORT_STATE


def reset_import_cache() -> None:
    """清除探测缓存（测试/调试用）。"""
    global _IMPORT_STATE, _IMPORT_ERROR, _VAD_STATE
    _IMPORT_STATE = None
    _IMPORT_ERROR = ""
    _VAD_STATE = None


def resolve_model_dir(model: str, data_dir: Path | None = None) -> Path:
    """模型目录解析：环境变量 CALLSCRIBE_WHISPER_MODEL_DIR（存在则用）→ {data_dir}/models/{model}。"""
    env = os.environ.get("CALLSCRIBE_WHISPER_MODEL_DIR", "").strip()
    if env:
        env_path = Path(env).expanduser()
        if env_path.exists():
            return env_path
    base = Path(data_dir) if data_dir is not None else config.resolve_data_dir()
    return base / "models" / model


def _model_ready(model_dir: Path) -> bool:
    return (model_dir / "model.bin").is_file()


class LocalWhisperEngine:
    """基于 faster-whisper 的离线本地转写引擎。"""

    name = "local"

    def __init__(self) -> None:
        # 按 (model_dir, compute_type) 缓存已加载的 WhisperModel（仅工作线程使用）
        self._models: dict[tuple[str, str], object] = {}

    # ----- 可用性 -----
    def status(self, settings: AppSettings) -> EngineStatus:
        model = settings.local_model or "small"
        if not _probe_import():
            return EngineStatus(
                available=False,
                reason="NOT_INSTALLED",
                message="未安装 faster-whisper，本地引擎不可用",
                hint=(
                    "在项目根执行：.venv\\Scripts\\python.exe -m pip install -r requirements-asr.txt"
                    "（或 pip install faster-whisper），完成后重启 CallScribe。"
                ),
            )
        model_dir = resolve_model_dir(model, settings.data_dir)
        if not _model_ready(model_dir):
            return EngineStatus(
                available=False,
                reason="MODEL_MISSING",
                message=f"未找到本地模型 {model}（需要 data/models/{model}/model.bin）",
                hint=(
                    f"执行 .venv\\Scripts\\python.exe -m app.engines.local_whisper --download-model {model} "
                    f"下载模型（首次约需联网，耗时取决于网速），或将已下载的 CTranslate2 模型目录放到 "
                    f"data/models/{model}/ 后重启服务。"
                ),
            )
        return EngineStatus(
            available=True,
            reason=None,
            message=f"本地 faster-whisper 可用（模型：{model}）",
            hint=None,
        )

    # ----- 转写 -----
    def _get_model(self, settings: AppSettings) -> object:
        model_name = settings.local_model or "small"
        model_dir = resolve_model_dir(model_name, settings.data_dir)
        key = (str(model_dir), "int8")
        cached = self._models.get(key)
        if cached is not None:
            return cached
        from faster_whisper import WhisperModel  # 惰性导入

        model = WhisperModel(str(model_dir), device="cpu", compute_type="int8")
        self._models[key] = model
        return model

    def transcribe(
        self,
        req: TranscribeRequest,
        progress_cb: Callable[[int], None],
    ) -> TranscribeResult:
        try:
            model = self._get_model(req.settings)
        except AppError:
            raise
        except Exception as exc:
            raise AppError("LOCAL_ASR_ERROR", f"本地 faster-whisper 转写失败：{_short_reason(exc)}")

        segments: list[RawSegment] = []
        result_language: str | None = None
        tracks = req.tracks or []
        n_tracks = max(1, len(tracks))
        for t_index, (speaker_id, _role, wav_path) in enumerate(tracks):
            channel = 0 if speaker_id == "spk0" else 1
            progress_cb(0)
            try:
                audio = _decode_audio(str(wav_path))
                language_arg = None if req.language == "auto" else req.language
                seg_iter, info = model.transcribe(  # type: ignore[attr-defined]
                    audio,
                    language=language_arg,
                    vad_filter=_vad_enabled(),
                    beam_size=5,
                    initial_prompt=_initial_prompt(language_arg),
                )
                if result_language is None:
                    detected = getattr(info, "language", None)
                    if req.language == "auto":
                        result_language = str(detected) if detected else "auto"
                    else:
                        result_language = req.language
                track_duration = float(getattr(info, "duration", 0) or 0)
                if track_duration <= 0:
                    track_duration = max(0.001, req.audio_info.duration_ms / 1000.0)
                for seg in seg_iter:
                    text = str(getattr(seg, "text", "") or "")
                    if not text.strip():
                        continue
                    segments.append(
                        RawSegment(
                            start=float(seg.start),
                            end=float(seg.end),
                            text=text.strip(),
                            channel=channel,
                            speaker_id=speaker_id,
                        )
                    )
                    end_sec = float(getattr(seg, "end", 0) or 0)
                    local_pct = int(min(100, max(0, 100.0 * end_sec / track_duration)))
                    progress_cb(local_pct)
                progress_cb(100)
            except Exception as exc:
                raise AppError("LOCAL_ASR_ERROR", f"本地 faster-whisper 转写失败：{_short_reason(exc)}")
        if result_language is None:
            result_language = req.language if req.language != "auto" else "auto"
        return TranscribeResult(engine="local", language=result_language, segments=segments, raw=None)


def _short_reason(exc: Exception) -> str:
    text = str(exc).replace("\r", " ").replace("\n", " ").strip()
    if len(text) > 120:
        text = text[:120] + "…"
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


# ---------------------------------------------------------------------------
# 模型下载 CLI（python -m app.engines.local_whisper --download-model small）
# ---------------------------------------------------------------------------
def _download_model(model: str) -> int:
    if model not in DOWNLOADABLE_MODELS:
        print(
            f"不支持的模型名：{model}。可选：{'、'.join(DOWNLOADABLE_MODELS)}",
            file=sys.stderr,
        )
        return 2
    data_dir = config.resolve_data_dir()
    config.ensure_data_dirs(data_dir)
    target = data_dir / "models" / model
    print(f"即将下载 faster-whisper 模型 {model} 到：{target}")
    print("（首次下载需要联网，体积较大，耗时取决于网速；请保持网络畅通）")
    try:
        from huggingface_hub import snapshot_download  # type: ignore[import-not-found]
    except Exception as exc:
        print(
            "无法导入 huggingface_hub（通常随 faster-whisper 一起安装）。\n"
            "请先执行：.venv\\Scripts\\python.exe -m pip install -r requirements-asr.txt\n"
            f"详细信息：{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    try:
        target.mkdir(parents=True, exist_ok=True)
        snapshot_download(
            repo_id=f"Systran/faster-whisper-{model}",
            local_dir=str(target),
        )
    except Exception as exc:
        print(
            "模型下载失败。请检查网络（或配置可用的 HuggingFace 镜像/代理）后重试；\n"
            "也可以手动下载 CTranslate2 模型并放到 data/models/<模型名>/（需包含 model.bin），\n"
            "或通过环境变量 CALLSCRIBE_WHISPER_MODEL_DIR 指向已有模型目录，然后重启服务。\n"
            f"详细信息：{type(exc).__name__}: {exc}",
            file=sys.stderr,
        )
        return 1
    if not (target / "model.bin").is_file():
        print(
            f"下载完成但未在 {target} 找到 model.bin，模型可能不完整，请重试。",
            file=sys.stderr,
        )
        return 1
    print(f"模型 {model} 已就绪：{target / 'model.bin'}")
    print("请重启 CallScribe 服务，本地引擎将自动可用。")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.engines.local_whisper",
        description="下载 faster-whisper 本地模型到 data/models/<model>/",
    )
    parser.add_argument(
        "--download-model",
        metavar="NAME",
        required=True,
        help=f"模型名：{' / '.join(DOWNLOADABLE_MODELS)}",
    )
    args = parser.parse_args(argv)
    return _download_model(args.download_model)


if __name__ == "__main__":  # pragma: no cover - CLI 入口
    raise SystemExit(main())
