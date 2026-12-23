#!/usr/bin/env python3
"""生成 CallScribe 的合成测试音频（WAV）。

合成测试音频，不含真实人声：全部内容由正弦波与幅度包络合成，仅用于离线演示、界面验收与自动化测试。
它不会被任何语音识别引擎当作真实人声，仅提供可被 `wave` / ffmpeg 正常解析的 PCM 音频。

约定：
- 仅使用 Python 标准库（argparse / math / struct / wave / array / pathlib / sys），无第三方依赖、不访问网络。
- 不写入仓库 `data/` 目录（若 --out 指向 `<仓库>/data/` 会直接报错退出）。
- dual 模式：双声道（16-bit PCM），左声道为「坐席」音（较低频率），右声道为「客户」音（较高频率），相位与包络不同；
  对应 CallScribe 的双声道分轨（声道 0 = 坐席 / 声道 1 = 客户）。
- mono 模式：单声道（16-bit PCM），对应单声道「说话人 1」场景。

用法示例：
    .venv/Scripts/python.exe scripts/make_sample_call.py --out sample_call.wav
    .venv/Scripts/python.exe scripts/make_sample_call.py --out tmp/mono.wav --mode mono --duration 5 --sample-rate 16000
"""

from __future__ import annotations

import argparse
import math
import wave
from array import array
from pathlib import Path

DEFAULT_OUT = "sample_call.wav"
DEFAULT_DURATION = 6.0
DEFAULT_SAMPLE_RATE = 16000
MIN_DURATION = 0.1
MAX_DURATION = 3600.0
MIN_SAMPLE_RATE = 8000
MAX_SAMPLE_RATE = 48000
SAMPLE_WIDTH_BYTES = 2  # 16-bit PCM

AGENT_FREQ_HZ = 320.0
CUSTOMER_FREQ_HZ = 520.0
AGENT_PEAK = 21000
CUSTOMER_PEAK = 18000

REPO_ROOT = Path(__file__).resolve().parent.parent
REPO_DATA_DIR = (REPO_ROOT / "data").resolve()


def _envelope(t: float, rate_hz: float, phase: float) -> float:
    """类语音的确定性幅度包络（0..1）：约 2.5 Hz 的起伏叠加 7 Hz 的音节式抖动。"""
    slow = 0.5 + 0.5 * math.sin(2.0 * math.pi * rate_hz * t + phase)
    fast = 0.65 + 0.35 * math.sin(2.0 * math.pi * 7.0 * t + phase * 0.5)
    return slow * fast


def synth_frames(duration: float, mode: str, sample_rate: int) -> array:
    """生成 16-bit 小端 PCM 采样（交错声道）。"""
    nframes = int(round(duration * sample_rate))
    samples = array("h")
    dual = mode == "dual"
    for i in range(nframes):
        t = i / sample_rate
        env_left = _envelope(t, 2.5, 0.0)
        left = int(AGENT_PEAK * env_left * math.sin(2.0 * math.pi * AGENT_FREQ_HZ * t))
        if dual:
            env_right = _envelope(t, 3.1, 1.1)
            right = int(CUSTOMER_PEAK * env_right * math.sin(2.0 * math.pi * CUSTOMER_FREQ_HZ * t))
            samples.append(left)
            samples.append(right)
        else:
            samples.append(left)
    return samples


def write_wav(out_path: Path, samples: array, channels: int, sample_rate: int) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_path), "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(SAMPLE_WIDTH_BYTES)
        wav.setframerate(sample_rate)
        wav.writeframes(samples.tobytes())


def _is_within_repo_data(target: Path) -> bool:
    try:
        target.resolve().relative_to(REPO_DATA_DIR)
        return True
    except ValueError:
        return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="make_sample_call.py",
        description=(
            "生成 CallScribe 合成测试音频（WAV）。合成测试音频，不含真实人声：仅由正弦波与幅度包络合成，"
            "用于离线演示、界面验收与自动化测试。"
        ),
        epilog=(
            "示例：python scripts/make_sample_call.py --out call.wav --duration 8 --mode dual --sample-rate 16000；"
            "不写入仓库 data/ 目录。"
        ),
    )
    parser.add_argument(
        "--out",
        "-o",
        default=DEFAULT_OUT,
        help=f"输出 WAV 文件路径（默认：当前目录下的 {DEFAULT_OUT}）",
    )
    parser.add_argument(
        "--duration",
        "-d",
        type=float,
        default=DEFAULT_DURATION,
        help=f"音频时长（秒，支持小数），默认 {DEFAULT_DURATION}，范围 {MIN_DURATION}–{MAX_DURATION}",
    )
    parser.add_argument(
        "--mode",
        "-m",
        choices=("dual", "mono"),
        default="dual",
        help="dual = 双声道（左：坐席低频音；右：客户高频音），mono = 单声道；默认 dual",
    )
    parser.add_argument(
        "--sample-rate",
        "-r",
        type=int,
        default=DEFAULT_SAMPLE_RATE,
        help=f"采样率 Hz，默认 {DEFAULT_SAMPLE_RATE}，范围 {MIN_SAMPLE_RATE}–{MAX_SAMPLE_RATE}",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    duration = float(args.duration)
    if not math.isfinite(duration) or duration < MIN_DURATION or duration > MAX_DURATION:
        parser.error(f"--duration 必须在 {MIN_DURATION}–{MAX_DURATION} 秒之间，当前：{args.duration}")
    sample_rate = int(args.sample_rate)
    if sample_rate < MIN_SAMPLE_RATE or sample_rate > MAX_SAMPLE_RATE:
        parser.error(f"--sample-rate 必须在 {MIN_SAMPLE_RATE}–{MAX_SAMPLE_RATE} Hz 之间，当前：{args.sample_rate}")
    mode = args.mode
    if mode not in ("dual", "mono"):
        parser.error(f"--mode 只能是 dual 或 mono，当前：{mode}")

    raw_out = str(args.out).strip()
    if not raw_out:
        parser.error("--out 不能为空")
    out_path = Path(raw_out).expanduser()
    if out_path.exists() and out_path.is_dir():
        parser.error(f"--out 指向的是目录，请给出 WAV 文件路径：{raw_out}")
    if out_path.suffix.lower() != ".wav":
        parser.error(f"--out 必须以 .wav 结尾：{raw_out}")
    if _is_within_repo_data(out_path):
        parser.error("不得写入仓库 data/ 目录，请用 --out 指定其他路径（如临时目录）")

    channels = 2 if mode == "dual" else 1
    samples = synth_frames(duration, mode, sample_rate)
    write_wav(out_path, samples, channels, sample_rate)

    nframes = len(samples) // channels
    duration_ms = int(round(nframes * 1000.0 / sample_rate))
    print("CallScribe 合成测试音频已生成（合成测试音频，不含真实人声）")
    print(f"  路径：{out_path.resolve()}")
    print(f"  模式：{mode}（{channels} 声道），采样率：{sample_rate} Hz，位深：16-bit PCM")
    print(f"  时长：{duration_ms} ms（{nframes} 帧）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
