// CallScribe 格式化与展示映射（纯函数，无 DOM 依赖）。

export const STATUS_LABEL = {
  queued: '排队中',
  processing: '处理中',
  completed: '已完成',
  failed: '失败'
};

export const ENGINE_LABEL = {
  auto: '自动',
  local: '本地 faster-whisper',
  cloud: '云端 ASR',
  demo: '演示引擎'
};

// 顶栏「引擎：xxx」胶囊文案
export const ENGINE_PILL = {
  local: '本地 Whisper',
  cloud: '云端 ASR',
  demo: '演示'
};

export const LANGUAGE_LABEL = {
  auto: '自动检测',
  zh: '中文',
  en: '英语',
  ja: '日语',
  ko: '韩语',
  yue: '粤语'
};

export const LOCAL_MODEL_LABEL = {
  tiny: 'tiny（最快，精度低）',
  base: 'base（较快）',
  small: 'small（推荐，均衡）',
  medium: 'medium（较慢，精度高）',
  'large-v3': 'large-v3（最慢，精度最高）'
};

export const ROLE_LABEL = {
  agent: '坐席',
  customer: '客户',
  speaker: '说话人'
};

// 说话人固定配色映射（DESIGN §4.5）：颜色只由 role 决定，不随改名变化。
const SPEAKER_PALETTE = {
  agent: { main: '#1B5E63', soft: '#E2F0F0', ink: '#0E3B3F' },
  customer: { main: '#A34E1C', soft: '#FBEADD', ink: '#6E3411' },
  speaker: { main: '#3F4C9E', soft: '#E9EBF8', ink: '#2A3470' }
};

// 扩展说话人（spk2、spk3…）依次循环的备用配色
const SPEAKER_EXTRA = [
  { main: '#237A52', soft: '#E1F2E8', ink: '#164F35' },
  { main: '#7A4A8C', soft: '#F1E7F5', ink: '#4E2E5B' },
  { main: '#8A6D0B', soft: '#F7EFD6', ink: '#5A4708' },
  { main: '#2B6CA3', soft: '#E4EFF8', ink: '#1C466B' }
];

/**
 * 按 role（及扩展声道号）返回说话人配色。
 * @param {string} role 'agent' | 'customer' | 'speaker' | 其他
 * @param {number} channel 来源声道
 */
export function speakerColors(role, channel = 0) {
  if (SPEAKER_PALETTE[role]) return SPEAKER_PALETTE[role];
  const ch = Number.isFinite(Number(channel)) ? Number(channel) : 0;
  const idx = Math.max(0, ch - 2) % SPEAKER_EXTRA.length;
  return SPEAKER_EXTRA[idx];
}

const FAILED_CODE_LABEL = {
  ENGINE_UNAVAILABLE: '所选引擎不可用',
  CLOUD_ASR_ERROR: '云端 ASR 调用失败',
  LOCAL_ASR_ERROR: '本地引擎转写失败',
  TRANSCRIBE_FAILED: '转写失败',
  UNSUPPORTED_AUDIO: '音频无法解析',
  FFMPEG_MISSING: '缺少可用的 ffmpeg',
  INTERRUPTED: '服务重启导致任务中断',
  INTERNAL_ERROR: '处理过程中发生内部错误'
};

// 列表项（JobListItem）不含 error_message 字段（API.md §1.2），
// 队列中的失败项用错误码对应的中文短句作为提示（详见实现报告「已知偏差」）。
export function failedShortLabel(errorCode) {
  return FAILED_CODE_LABEL[errorCode] || '处理失败';
}

export function summarySourceLabel(source) {
  if (source === 'llm') return 'AI 摘要';
  if (source === 'rule') return '规则摘要';
  return '—';
}

function pad2(n) {
  return String(n).padStart(2, '0');
}

/**
 * 时钟格式：< 1 小时为 mm:ss，≥ 1 小时为 h:mm:ss，秒向下取整。
 */
export function formatClock(totalSec) {
  const s = Math.max(0, Math.floor(Number(totalSec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return h > 0 ? `${h}:${pad2(m)}:${pad2(sec)}` : `${pad2(m)}:${pad2(sec)}`;
}

// 固定 HH:MM:SS（用于时间戳的完整区间 title 提示）
export function formatFullClock(totalSec) {
  const s = Math.max(0, Math.floor(Number(totalSec) || 0));
  return `${pad2(Math.floor(s / 3600))}:${pad2(Math.floor((s % 3600) / 60))}:${pad2(s % 60)}`;
}

export function formatRangeTitle(start, end) {
  return `${formatFullClock(start)} – ${formatFullClock(end)}`;
}

export function formatDurationMs(ms) {
  if (ms === null || ms === undefined || ms === '' || !Number.isFinite(Number(ms))) return '--:--';
  return formatClock(Number(ms) / 1000);
}

export function formatBytes(bytes) {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n < 0) return '—';
  if (n < 1024) return `${Math.round(n)} B`;
  const kb = n / 1024;
  if (kb < 1024) return `${kb < 10 ? kb.toFixed(1) : Math.round(kb)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb < 100 ? mb.toFixed(1) : Math.round(mb)} MB`;
  return `${(mb / 1024).toFixed(2)} GB`;
}

function parseIso(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

// 本地时区「YYYY-MM-DD HH:mm」
export function formatDateTime(iso) {
  const d = parseIso(iso);
  if (!d) return '—';
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

// 本地时区「MM-DD HH:mm」（队列项元信息）
export function formatShortDateTime(iso) {
  const d = parseIso(iso);
  if (!d) return '—';
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

// 统计卡「累计录音时长」：X 小时 Y 分 / X 分 Y 秒 / Y 秒
export function formatStatsDuration(ms) {
  const total = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  if (total >= 3600) {
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    return `${h} 小时 ${m} 分`;
  }
  if (total >= 60) {
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m} 分 ${s} 秒`;
  }
  return `${total} 秒`;
}

export function clampPct(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(100, Math.round(n)));
}
