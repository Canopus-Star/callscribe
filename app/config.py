"""路径解析、常量与通用工具（对应 DESIGN §5.4 / §8 / §6）。"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

# 项目根 = app/ 的父目录
REPO_ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = REPO_ROOT / "web"
STATIC_DIR = WEB_DIR / "static"
INDEX_HTML = WEB_DIR / "index.html"

APP_NAME = "CallScribe"
API_VERSION = "v1"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765

# 允许上传的扩展名（小写，含点）。顺序即错误提示中的顺序。
ALLOWED_EXTENSIONS: tuple[str, ...] = (
    ".wav",
    ".mp3",
    ".m4a",
    ".amr",
    ".aac",
    ".flac",
    ".ogg",
    ".opus",
    ".wma",
    ".mp4",
    ".webm",
)
SUPPORTED_EXT_HINT = "wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等音频文件"

# 枚举
ENGINE_VALUES: tuple[str, ...] = ("auto", "local", "cloud", "demo")
LANGUAGE_VALUES: tuple[str, ...] = ("auto", "zh", "en", "ja", "ko", "yue")
LOCAL_MODEL_VALUES: tuple[str, ...] = ("tiny", "base", "small", "medium", "large-v3")
JOB_STATUS_VALUES: tuple[str, ...] = ("queued", "processing", "completed", "failed")
EXPORT_FORMATS: tuple[str, ...] = ("txt", "srt", "md", "docx", "json")

# 设置默认值（DESIGN §8.1）
DEFAULT_SETTINGS: dict[str, object] = {
    "default_engine": "auto",
    "language": "auto",
    "local_model": "small",
    "cloud_asr_base_url": "",
    "cloud_asr_api_key": "",
    "cloud_asr_model": "whisper-1",
    "llm_enabled": False,
    "llm_base_url": "",
    "llm_api_key": "",
    "llm_model": "gpt-4o-mini",
    "max_upload_mb": 200,
}

# 上传读取块大小（1 MiB）
UPLOAD_CHUNK_SIZE = 1024 * 1024

# 说话人默认定义（DESIGN §6.4）
SPEAKER_DEFAULTS: dict[str, dict[str, object]] = {
    "spk0_dual": {"speaker_id": "spk0", "default_name": "坐席", "role": "agent", "channel": 0},
    "spk1_dual": {"speaker_id": "spk1", "default_name": "客户", "role": "customer", "channel": 1},
    "spk0_mono": {"speaker_id": "spk0", "default_name": "说话人 1", "role": "speaker", "channel": 0},
}

# 摘要关键词词表（DESIGN §7.7.1，有序）
SUMMARY_KEYWORD_VOCAB: tuple[str, ...] = (
    "账单",
    "套餐",
    "扣费",
    "费用",
    "增值服务",
    "退款",
    "订单",
    "到账",
    "宽带",
    "网络",
    "故障",
    "维修",
    "上门",
    "预约",
    "停机",
    "保号",
    "续费",
    "优惠",
    "活动",
    "发票",
    "验证码",
    "密码",
    "回访",
    "投诉",
    "核查",
)

TITLE_MAX_LEN = 120
DEFAULT_TITLE = "未命名通话"
MAX_UPLOAD_MB_LIMIT = 1024
MIN_UPLOAD_MB_LIMIT = 1


def utc_now_iso() -> str:
    """当前 UTC 时间，ISO 8601 秒精度带 Z（如 2026-12-23T10:30:00Z）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_data_dir(data_dir: str | os.PathLike[str] | None = None) -> Path:
    """解析数据目录（DESIGN §5.4）：参数 > 环境变量 CALLSCRIBE_DATA_DIR > <repo>/data。"""
    if data_dir is not None:
        return Path(data_dir).expanduser().resolve()
    env = os.environ.get("CALLSCRIBE_DATA_DIR", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (REPO_ROOT / "data").resolve()


def ensure_data_dirs(data_dir: Path) -> None:
    """确保数据目录及其子目录存在：data_dir、uploads/、work/、models/。"""
    for sub in (data_dir, data_dir / "uploads", data_dir / "work", data_dir / "models"):
        sub.mkdir(parents=True, exist_ok=True)


def demo_delay_ms() -> int:
    """调试开关 CALLSCRIBE_DEMO_DELAY_MS（默认 0）：demo 每推进一个阶段前额外等待的毫秒数。"""
    raw = os.environ.get("CALLSCRIBE_DEMO_DELAY_MS", "").strip()
    if not raw:
        return 0
    try:
        value = int(raw)
    except ValueError:
        return 0
    return max(0, min(value, 60_000))


def format_clock_ms(ms: int | float) -> str:
    """时间字符串（DESIGN §6.5）：< 1 小时 → `mm:ss`；≥ 1 小时 → `h:mm:ss`；秒向下取整。"""
    total_seconds = int(float(ms) // 1000)
    if total_seconds < 0:
        total_seconds = 0
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes:02d}:{seconds:02d}"


def format_srt_clock_ms(ms: int | float) -> str:
    """SRT 时间戳：`HH:MM:SS,mmm`。"""
    ms_int = int(round(float(ms)))
    if ms_int < 0:
        ms_int = 0
    total_seconds, millis = divmod(ms_int, 1000)
    hours, rem = divmod(total_seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def mask_key(key: str | None) -> str | None:
    """API Key 掩码（DESIGN §8.2 / API §1.4）。"""
    if not key:
        return None
    if len(key) >= 8:
        return f"{key[:3]}****{key[-4:]}"
    return "****"
