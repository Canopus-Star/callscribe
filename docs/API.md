# CallScribe API 契约（API）

> 版本：v1（2026-12-23，与 `docs/DESIGN.md` v1.0 配套冻结）
> 读者：backend-implementer（实现）、frontend-implementer（调用）、test-writer（断言）、verifier（验收）
> 冲突处理：字段名、状态码、示例以本文档为准；算法、视觉、文案以 `docs/DESIGN.md` 为准。

---

## 0. 通用约定

| 项 | 约定 |
|---|---|
| Base URL | `http://127.0.0.1:8765`（默认端口 8765，`run.py --port` 可改；前端一律使用同源相对路径 `/api/...`） |
| 数据格式 | 除上传（`multipart/form-data`）与导出（文件流）外，请求与响应均为 `application/json; charset=utf-8`；不启用 CORS；无鉴权 |
| 字段命名 | 所有 JSON 字段 `snake_case`；枚举值为小写英文；布尔为 JSON `true/false`；缺失/未产生的值为 `null`（不使用空字符串代替 `null`，文本字段 `transcript_text` 例外） |
| 时间戳 | 一律 **ISO 8601 UTC，秒精度，带 `Z` 后缀**，例：`2026-12-23T10:30:00Z`（无毫秒、无时区偏移） |
| 任务 ID | `uuid4().hex`：32 位小写十六进制字符串，例 `3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8` |
| 时长字段 | `duration_ms`（整数毫秒）；`duration_sec`（浮点秒 = `duration_ms / 1000`）；分段 `start`/`end` 为浮点秒，四舍五入到 2 位小数 |
| 分页 | `page` 从 1 开始，`page_size` 默认 10、范围 1–50；超出范围的 `page` 返回空 `items` 与正确的 `total`（不报错）；`pages = ceil(total / page_size)`，`total == 0` 时 `pages = 0` |
| 统一错误体 | 所有非 2xx 的 `/api/*` 响应（含 404 路径不存在、405、422、500）body 为：`{"error": {"code": "<错误码>", "message": "<中文说明>", "details": null \| 对象 \| 数组}}`，见 §2 |
| 成功响应包装 | 单资源接口直接返回资源对象（JobDetail / Settings / Stats）；列表返回 `{items, total, page, page_size, pages}`；删除返回 `{deleted, job_id}`；无额外 `{data: ...}` 包装 |
| 缓存 | 所有 `/api/*` 响应带 `Cache-Control: no-store`；前端轮询不使用浏览器缓存（`fetch` 默认 `cache: "no-store"` 亦可） |
| `/api/*` 未知路径 | 返回 JSON 统一错误体 404 `NOT_FOUND`（不得返回 HTML）；非 `/api/` 的未知路径按静态站点处理（404 纯文本或跳转 `#/workbench` 均可，建议返回 `index.html` 以外的最简 404） |

### 0.1 枚举值总表

| 枚举 | 取值 | 中文含义 |
|---|---|---|
| `jobs.status` | `queued` | 排队中：已入队，等待工作线程 |
| | `processing` | 处理中：正在执行管线 |
| | `completed` | 已完成：转写、摘要、语音人信息全部就绪，可导出 |
| | `failed` | 失败：`error_code`/`error_message` 有值，可重试 |
| `jobs.stage` | `queued` | 排队等待（`status=queued` 时固定为此值） |
| | `probing` | 解析音频信息（时长/声道/采样率） |
| | `extracting` | 音频转码预处理（生成 16 kHz 单声道 WAV） |
| | `transcribing` | 语音转写（调用引擎） |
| | `merging` | 时间轴合并与分段整理 |
| | `summarizing` | 生成摘要（规则或 LLM） |
| | `done` | 完成（`status=completed` 时固定为此值） |
| | `failed` | 失败（`status=failed` 时固定为此值） |
| `engine`（`engine_requested` / 创建任务时的 `engine` 字段 / `default_engine`） | `auto` \| `local` \| `cloud` \| `demo` | 自动解析 / 本地 faster-whisper / 云端 OpenAI 兼容 ASR / 离线演示引擎 |
| `engine_used` | `local` \| `cloud` \| `demo` \| `null` | 实际使用的引擎；任务开始转写前为 `null` |
| `speakers[].role` / `segments[].role` | `agent` | 坐席（双声道声道 0，`spk0`，默认名「坐席」） |
| | `customer` | 客户（双声道声道 1，`spk1`，默认名「客户」） |
| | `speaker` | 单声道说话人（`spk0`，默认名「说话人 1」） |
| `audio_mode` | `dual` \| `mono` \| `null` | 双声道 / 单声道 / 尚未探测 |
| `language` | `auto` \| `zh` \| `en` \| `ja` \| `ko` \| `yue` | 请求语言；任务上的 `language` 字段为生效语言（如 `zh`） |
| `summary.source` | `rule` \| `llm` | 规则摘要 / AI 摘要 |
| `local_model` | `tiny` \| `base` \| `small` \| `medium` \| `large-v3` | 本地 faster-whisper 模型名 |
| 导出 `format` | `txt` \| `srt` \| `md` \| `docx` \| `json` | 导出格式 |

### 0.2 端点总览（基线，不得改名/删减）

| # | 方法与路径 | 说明 | 成功码 |
|---|---|---|---|
| 1 | `GET /api/health` | 健康检查与服务/引擎状态 | 200 |
| 2 | `GET /api/settings` | 读取设置（Key 仅掩码） | 200 |
| 3 | `PUT /api/settings` | 部分更新设置 | 200 |
| 4 | `POST /api/jobs` | 上传一个音频并创建转写任务（multipart） | 202 |
| 5 | `GET /api/jobs` | 任务列表（分页 / 搜索 `q` / 状态筛选 `status`） | 200 |
| 6 | `GET /api/jobs/{id}` | 任务详情（含 speakers / summary / segments） | 200 |
| 7 | `DELETE /api/jobs/{id}` | 删除任务及其文件 | 200 |
| 8 | `POST /api/jobs/{id}/retry` | 重试失败任务 | 202 |
| 9 | `PATCH /api/jobs/{id}/speakers` | 说话人改名 | 200 |
| 10 | `GET /api/jobs/{id}/export?format=txt\|srt\|md\|docx\|json` | 导出文件 | 200 |
| 11 | `GET /api/stats` | 历史记录页统计 | 200 |
| — | `GET /`、`GET /static/*` | 前端静态资源（非 API） | 200 / 304 / 404 |

### 0.3 任务状态机

```
                ┌──────────── retry（仅 failed）────────────┐
                ▼                                           │
  POST /api/jobs ──▶ [queued] ──出队──▶ [processing] ──成功──▶ [completed]
                       │                   │
                       │                   └──任意阶段异常──▶ [failed] ──retry──┘
                       └──服务重启（启动恢复）──▶ [failed] (error_code=INTERRUPTED)
  DELETE：queued / completed / failed 可直接删除；processing 返回 409 JOB_BUSY
  改名：仅 completed 允许；重试：仅 failed 允许；导出：仅 completed 允许
```

- `processing` 内的 stage 顺序固定为：`probing → extracting → transcribing → merging → summarizing → done`（demo 引擎跳过实际转码但仍写 `extracting`）。
- `progress` 为 0–100 整数，阶段区间见 DESIGN §6.1（queued=0；probing 1–8；extracting 8–20；transcribing 20–80；merging 80–88；summarizing 88–98；done=100；failed 保留失败瞬间值）。
- 同一任务同一时刻只处于一个 `status`；`status` 与 `stage` 的合法组合只有：`(queued, queued)`、`(processing, probing|extracting|transcribing|merging|summarizing)`、`(completed, done)`、`(failed, failed)`。

---

## 1. 资源字段定义

### 1.1 JobDetail（任务详情；`POST /api/jobs`、`GET /api/jobs/{id}`、`POST /api/jobs/{id}/retry` 返回）

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `id` | string | 否 | 任务 ID（32 位十六进制） |
| `title` | string | 否 | 标题；创建时取表单 `title`，否则取原始文件名去扩展名（≤120 字符，空则「未命名通话」） |
| `original_filename` | string | 否 | 客户端上传时的原始文件名（仅展示/搜索） |
| `file_ext` | string | 否 | 小写扩展名含点，如 `.wav` |
| `file_size` | int | 否 | 上传文件字节数 |
| `duration_ms` | int | 是 | 音频时长（毫秒），探测前为 `null` |
| `duration_sec` | number | 是 | `duration_ms / 1000`，保留 1 位小数；探测前为 `null` |
| `channels` | int | 是 | 声道数，探测前为 `null` |
| `sample_rate` | int | 是 | 采样率（Hz），探测前为 `null` |
| `audio_mode` | string | 是 | `dual` / `mono`，探测前为 `null` |
| `status` | string | 否 | `queued` / `processing` / `completed` / `failed` |
| `stage` | string | 否 | 见 §0.1 |
| `stage_message` | string | 否 | 当前阶段中文短句，如「正在转写（第 1/2 声道）」 |
| `progress` | int | 否 | 0–100 |
| `engine_requested` | string | 否 | 创建任务时确定的请求引擎：`auto` / `local` / `cloud` / `demo`（不随后续设置变化） |
| `engine_used` | string | 是 | 实际使用引擎 `local` / `cloud` / `demo`；开始转写前为 `null` |
| `is_demo` | bool | 否 | `engine_used == "demo"`；即演示引擎生成内容，非真实语音识别 |
| `language` | string | 是 | 生效语言（如 `zh`、`en`）；未完成或无法确定时为 `null`。demo 固定 `zh` |
| `error_code` | string | 是 | 任务级错误码（§2.2），仅 `failed` 时有值 |
| `error_message` | string | 是 | 面向用户的中文失败原因，仅 `failed` 时有值 |
| `created_at` | string | 否 | 创建时间（ISO 8601 UTC） |
| `updated_at` | string | 否 | 最后更新时间 |
| `started_at` | string | 是 | 开始处理时间（首次进入 `processing`）；未开始为 `null` |
| `completed_at` | string | 是 | 终态时间（`completed` 或 `failed`）；未结束为 `null` |
| `segment_count` | int | 否 | 分段总数（未完成时为 0） |
| `char_count` | int | 否 | 所有分段文本字符数之和（`len(text)` 累加；未完成时为 0） |
| `speakers` | array\<Speaker\> | 否 | 说话人列表；任务未完成时为 `[]`；按 `channel` 升序、`speaker_id` 升序 |
| `summary` | object \| null | 是 | 摘要对象（§1.3）；未完成时为 `null` |
| `segments` | array\<Segment\> | 否 | 分段列表，按 `index` 升序；未完成时为 `[]` |

> 详情响应**不含** `transcript_text` 与 `stored_path`（内部字段）。

**Speaker 对象**

| 字段 | 类型 | 说明 |
|---|---|---|
| `speaker_id` | string | `spk0`（声道 0 / 单声道）、`spk1`（声道 1） |
| `name` | string | 当前展示名；默认「坐席」/「客户」/「说话人 1」，改名后为新名字 |
| `default_name` | string | 默认名（固定不随改名变化） |
| `role` | string | `agent` / `customer` / `speaker` |
| `channel` | int | 0 或 1 |
| `renamed` | bool | `name != default_name` |
| `segment_count` | int | 该说话人的分段数量 |

**Segment 对象**

| 字段 | 类型 | 说明 |
|---|---|---|
| `index` | int | 从 0 开始的连续序号（合并后重排） |
| `start` | number | 起始秒（2 位小数，相对整段音频） |
| `end` | number | 结束秒（2 位小数，`end > start`） |
| `speaker_id` | string | 所属说话人 ID |
| `speaker_name` | string | 说话人**当前**展示名（读取时由 `speakers` 表联查；改名后立即体现） |
| `role` | string | `agent` / `customer` / `speaker` |
| `channel` | int | 0 或 1（来源声道） |
| `text` | string | 该段转写文本（非空） |

### 1.2 JobListItem（列表项；`GET /api/jobs` 的 `items[]`）

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `id` | string | 否 | 任务 ID |
| `title` | string | 否 | 标题 |
| `original_filename` | string | 否 | 原始文件名 |
| `file_ext` | string | 否 | 扩展名 |
| `file_size` | int | 否 | 字节数 |
| `duration_ms` | int | 是 | 时长（毫秒） |
| `channels` | int | 是 | 声道数 |
| `audio_mode` | string | 是 | `dual` / `mono` / `null` |
| `status` | string | 否 | 任务状态 |
| `stage` | string | 否 | 当前阶段 |
| `progress` | int | 否 | 0–100 |
| `engine_used` | string | 是 | `local` / `cloud` / `demo` / `null` |
| `is_demo` | bool | 否 | 是否演示引擎产出 |
| `summary_source` | string | 是 | `rule` / `llm` / `null`（= `summary.source`，未生成为 `null`） |
| `error_code` | string | 是 | 失败错误码 |
| `speaker_count` | int | 否 | 说话人数量（未完成时 0） |
| `segment_count` | int | 否 | 分段数量（未完成时 0） |
| `created_at` | string | 否 | 创建时间 |
| `updated_at` | string | 否 | 更新时间 |
| `completed_at` | string | 是 | 完成/失败时间 |

> 列表项**不含** `segments`、`summary`、`speakers`、`stage_message`、`error_message`、`language`、`engine_requested`、`sample_rate`、`started_at`。

### 1.3 Summary 对象（`job.summary`）

| 字段 | 类型 | 可空 | 说明 |
|---|---|---|---|
| `summary` | string | 否 | 通话概述段落（≤200 字；规则版为固定模板，LLM 版为模型输出） |
| `key_points` | array\<string\> | 否 | 关键要点，最多 5 条（LLM 最多 6 条）；可为 `[]` |
| `action_items` | array\<string\> | 否 | 待办/承诺事项，最多 5 条；可为 `[]`；规则版格式 `"{说话人名}：{句子}"` |
| `keywords` | array\<string\> | 否 | 主题关键词，最多 6 个（LLM 最多 8 个）；规则版至少 1 个 |
| `source` | string | 否 | `rule` 规则摘要 / `llm` AI 摘要 |
| `generated_at` | string | 否 | 生成时间（ISO 8601 UTC） |
| `model` | string | 是 | 仅 `source="llm"` 时出现：使用的 LLM 模型名 |
| `fallback_reason` | string | 是 | 仅「LLM 已启用且已配置但失败回退」时出现：中文回退原因，如「AI 摘要调用超时，已回退规则摘要」 |

### 1.4 Settings 对象（`GET/PUT /api/settings`）

| 字段 | 类型 | 说明 |
|---|---|---|
| `default_engine` | string | 默认引擎：`auto`（默认）/ `local` / `cloud` / `demo` |
| `language` | string | 默认识别语言：`auto`（默认）/ `zh` / `en` / `ja` / `ko` / `yue` |
| `local_model` | string | 本地模型名，默认 `small` |
| `cloud_asr` | object | 云端 ASR 配置：`base_url`(string，默认 `""`，无尾斜杠)、`model`(string，默认 `whisper-1`)、`api_key_set`(bool)、`api_key_masked`(string\|null) |
| `llm` | object | AI 摘要配置：`enabled`(bool，默认 `false`)、`base_url`(string，默认 `""`)、`model`(string，默认 `gpt-4o-mini`)、`api_key_set`(bool)、`api_key_masked`(string\|null) |
| `max_upload_mb` | int | 单文件上传上限（MB），默认 `200`，范围 1–1024 |
| `updated_at` | string | 设置最后保存时间（ISO 8601 UTC） |
| `options` | object | 可选项（供前端渲染下拉/单选）：`default_engine`(string[])、`language`(string[])、`local_model`(string[]) |
| `engine_status` | object | 与 `GET /api/health` 的 `engines` 字段**完全相同**的结构（`local` / `cloud` / `demo`） |

> **响应中绝不含 `api_key` 明文字段**。`api_key_masked` 规则：未设置 → `null`；长度 ≥ 8 → 前 3 位 + `****` + 后 4 位（如 `sk-****abcd`）；长度 < 8 → `****`。

---

## 2. 统一错误体与错误码

### 2.1 错误体格式

```json
{
  "error": {
    "code": "JOB_NOT_FOUND",
    "message": "任务不存在或已被删除",
    "details": null
  }
}
```

- `code`：大写蛇形枚举；`message`：中文、可直接展示给用户、不含堆栈/密钥/绝对路径；`details`：`null` 或对象/数组（仅 `VALIDATION_ERROR` 时为数组，形如 `[{"field": "status", "reason": "Input should be 'queued', 'processing', 'completed' or 'failed'"}]`）。
- 所有非 2xx `/api/*` 响应必须严格遵守此结构（FastAPI 默认的 `{"detail": ...}` 必须被异常处理器替换）。

### 2.2 错误码表

| HTTP | code | 触发端点/场景 | message 示例 |
|---|---|---|---|
| 400 | `BAD_REQUEST` | 通用请求错误（无法解析的表单/字段类型等） | 请求参数不合法 |
| 400 | `EMPTY_FILE` | `POST /api/jobs` 文件为 0 字节 | 文件为空，无法上传 |
| 400 | `INVALID_EXPORT_FORMAT` | `GET /api/jobs/{id}/export` 的 `format` 不在枚举内 | 不支持的导出格式：pdf（可选：txt、srt、md、docx、json） |
| 404 | `NOT_FOUND` | 未知 `/api/*` 路径 | 接口不存在 |
| 404 | `JOB_NOT_FOUND` | `{id}` 不存在（#6 #7 #8 #9 #10） | 任务不存在或已被删除 |
| 405 | `METHOD_NOT_ALLOWED` | 方法不允许 | 请求方法不被允许 |
| 409 | `JOB_BUSY` | `DELETE` 一个 `processing` 状态的任务 | 任务正在处理中，暂不能删除，请稍后再试 |
| 409 | `JOB_NOT_RETRYABLE` | `retry` 一个非 `failed` 任务 | 仅失败的任务可以重试 |
| 409 | `JOB_NOT_EDITABLE` | `PATCH speakers` 一个非 `completed` 任务 | 任务完成后才能修改说话人名称 |
| 409 | `EXPORT_NOT_READY` | `export` 一个非 `completed` 任务 | 任务尚未完成，暂不能导出 |
| 413 | `FILE_TOO_LARGE` | `POST /api/jobs` 文件超过 `max_upload_mb` | 文件超过 200 MB 上限，请压缩或裁剪后重试（数字为当前上限） |
| 415 | `UNSUPPORTED_FILE_TYPE` | 扩展名不在白名单（或缺少扩展名） | 不支持的文件类型：.txt，请上传 wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等音频文件 |
| 422 | `VALIDATION_ERROR` | 查询参数/JSON 请求体/表单字段校验失败（非法枚举、类型错误、缺必填字段、超长、未知字段等） | 请求参数校验失败 |
| 422 | `INVALID_SPEAKER` | `PATCH speakers` 中 `speaker_id` 不存在/重复，或 `name` 非法 | 说话人不存在：spk9 |
| 500 | `INTERNAL_ERROR` | 未捕获异常 | 服务器内部错误，请稍后重试 |
| 503 | `SERVICE_UNAVAILABLE` | 保留（默认不触发） | 服务暂不可用，请稍后重试 |

校验失败示例（422）：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "请求参数校验失败",
    "details": [
      {"field": "status", "reason": "Input should be 'queued', 'processing', 'completed' or 'failed'"}
    ]
  }
}
```

### 2.3 任务级错误码（`job.error_code`，出现在 JobDetail / JobListItem，不用于 HTTP 错误体）

| error_code | 触发场景 | error_message 示例 |
|---|---|---|
| `ENGINE_UNAVAILABLE` | `engine_requested` 显式指定了不可用的引擎（`local` 未安装/模型缺失，或 `cloud` 未配置） | 未安装 faster-whisper，本地引擎不可用。在项目根执行：.venv\Scripts\python.exe -m pip install -r requirements-asr.txt（或 pip install faster-whisper），完成后重启 CallScribe。 |
| `FFMPEG_MISSING` | 需要 ffmpeg 解码/转码但 `imageio-ffmpeg` 不可用（非 WAV 文件探测或转码阶段） | 未找到可用的 ffmpeg（imageio-ffmpeg 不可用），无法处理该音频格式。请重新安装依赖后重试 |
| `UNSUPPORTED_AUDIO` | 音频损坏、无音频流、时长为 0、转码失败 | 音频文件无法解析，请确认文件完整且为受支持的音频格式 |
| `CLOUD_ASR_ERROR` | 云端 ASR 连接失败/超时/非 2xx/响应无法解析 | 云端 ASR 调用失败：HTTP 401；Incorrect API key provided（响应体截断 200 字符，绝不含 Key） |
| `LOCAL_ASR_ERROR` | 本地 faster-whisper 模型加载或推理异常 | 本地 faster-whisper 转写失败：{简短原因} |
| `TRANSCRIBE_FAILED` | 转写阶段其他异常 | 转写失败：{简短原因} |
| `INTERRUPTED` | 服务启动时发现遗留的 `queued`/`processing` 任务 | 服务重启导致任务中断，请点击重试 |
| `INTERNAL_ERROR` | 管线其他阶段未预期异常 | 处理过程中发生内部错误，请重试 |

> 摘要生成失败**不会**使任务失败（规则回退，见 DESIGN §7.7）；`error_message` ≤ 300 字符、无换行。

---

## 3. 端点详细定义

### 3.1 `GET /api/health`

获取服务健康状态、引擎可用性、当前 auto 解析结果与队列概况。**不得发起任何网络请求**，须在 50 ms 内返回，ffmpeg 缺失或引擎不可用也返回 200。

- 请求参数：无
- 响应 `200`：

```json
{
  "status": "ok",
  "app": "CallScribe",
  "version": "0.1.0",
  "api_version": "v1",
  "server_time": "2026-12-23T10:30:00Z",
  "data_dir": "C:/Users/Administrator/WorkBuddy/2026-12-23-18-20-33/data",
  "ffmpeg": {
    "available": true,
    "source": "imageio-ffmpeg",
    "version": "7.1",
    "path": "C:/Users/Administrator/WorkBuddy/2026-12-23-18-20-33/.venv/Lib/site-packages/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe"
  },
  "engines": {
    "local": {
      "available": false,
      "reason": "NOT_INSTALLED",
      "message": "未安装 faster-whisper，本地引擎不可用",
      "hint": "在项目根执行：.venv\\Scripts\\python.exe -m pip install -r requirements-asr.txt（或 pip install faster-whisper），完成后重启 CallScribe。",
      "model": "small"
    },
    "cloud": {
      "available": false,
      "reason": "NOT_CONFIGURED",
      "message": "云端 ASR 尚未配置（需要 Base URL、API Key 与模型名）",
      "hint": "在「设置 → 云端 ASR」中填写 OpenAI 兼容服务的 Base URL、API Key 与模型名后保存。",
      "base_url": "",
      "model": "whisper-1"
    },
    "demo": {
      "available": true,
      "reason": null,
      "message": "离线演示引擎可用（生成演示数据，非真实语音识别结果）",
      "hint": null
    }
  },
  "auto_engine": "demo",
  "demo_mode": true,
  "llm": {
    "configured": false,
    "enabled": false,
    "summary_mode": "rule"
  },
  "queue": {
    "pending": 0,
    "processing": 0,
    "max_upload_mb": 200
  }
}
```

字段说明：

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | string | 固定 `"ok"` |
| `app` | string | 固定 `"CallScribe"` |
| `version` | string | 应用版本，`app/__init__.py` 的 `__version__`（`"0.1.0"`） |
| `api_version` | string | 固定 `"v1"` |
| `server_time` | string | 服务器当前 UTC 时间（ISO 8601） |
| `data_dir` | string | 实际数据目录绝对路径（正斜杠或系统分隔符均可） |
| `ffmpeg.available` | bool | `imageio-ffmpeg` 是否可用（可获取可执行文件） |
| `ffmpeg.source` | string | `"imageio-ffmpeg"` 或 `"none"` |
| `ffmpeg.version` / `ffmpeg.path` | string \| null | ffmpeg 版本与可执行文件路径；不可用时 `null` |
| `engines.local` | object | `available`(bool)、`reason`(`NOT_INSTALLED`（未安装或依赖缺失导致 import 失败）\|`MODEL_MISSING`\|`IMPORT_ERROR`（保留）\|`null`)、`message`(string)、`hint`(string\|null)、`model`(string，当前 `local_model`) |
| `engines.cloud` | object | `available`(bool)、`reason`(`NOT_CONFIGURED`\|`null`)、`message`(string)、`hint`(string\|null)、`base_url`(string，未配置时 `""`)、`model`(string) |
| `engines.demo` | object | `available`(恒 `true`)、`reason`(恒 `null`)、`message`(string)、`hint`(恒 `null`) |
| `auto_engine` | string | 此刻按 auto 规则会选中的引擎：`local` → `cloud` → `demo` |
| `demo_mode` | bool | `auto_engine == "demo"`；为真时前端顶栏显示「演示模式」 |
| `llm.configured` | bool | LLM 的 `base_url` 非空 且 `api_key` 已保存 且 `model` 非空 |
| `llm.enabled` | bool | 设置中的 `llm.enabled` |
| `llm.summary_mode` | string | `enabled && configured` → `"llm"`，否则 `"rule"` |
| `queue.pending` | int | `status='queued'` 的任务数 |
| `queue.processing` | int | `status='processing'` 的任务数（0 或 1） |
| `queue.max_upload_mb` | int | 当前单文件上传上限 |

- 状态码：`200`（始终；即使引擎全部不可用）。

---

### 3.2 `GET /api/settings`

- 请求参数：无
- 响应 `200`：

```json
{
  "default_engine": "auto",
  "language": "auto",
  "local_model": "small",
  "cloud_asr": {
    "base_url": "",
    "model": "whisper-1",
    "api_key_set": false,
    "api_key_masked": null
  },
  "llm": {
    "enabled": false,
    "base_url": "",
    "model": "gpt-4o-mini",
    "api_key_set": false,
    "api_key_masked": null
  },
  "max_upload_mb": 200,
  "updated_at": "2026-12-23T10:00:00Z",
  "options": {
    "default_engine": ["auto", "local", "cloud", "demo"],
    "language": ["auto", "zh", "en", "ja", "ko", "yue"],
    "local_model": ["tiny", "base", "small", "medium", "large-v3"]
  },
  "engine_status": {
    "local": {"available": false, "reason": "NOT_INSTALLED", "message": "未安装 faster-whisper，本地引擎不可用", "hint": "在项目根执行：.venv\\Scripts\\python.exe -m pip install -r requirements-asr.txt（或 pip install faster-whisper），完成后重启 CallScribe。", "model": "small"},
    "cloud": {"available": false, "reason": "NOT_CONFIGURED", "message": "云端 ASR 尚未配置（需要 Base URL、API Key 与模型名）", "hint": "在「设置 → 云端 ASR」中填写 OpenAI 兼容服务的 Base URL、API Key 与模型名后保存。", "base_url": "", "model": "whisper-1"},
    "demo": {"available": true, "reason": null, "message": "离线演示引擎可用（生成演示数据，非真实语音识别结果）", "hint": null}
  }
}
```

已配置 Key 后的示例片段（注意：没有 `api_key` 字段）：

```json
"cloud_asr": {
  "base_url": "https://api.example.com/v1",
  "model": "whisper-1",
  "api_key_set": true,
  "api_key_masked": "sk-****abcd"
}
```

- 状态码：`200`；`500 INTERNAL_ERROR`。

---

### 3.3 `PUT /api/settings`

部分更新设置；只覆盖请求体中出现的字段。请求体为 JSON 对象，**未知字段（含嵌套对象内的未知字段）返回 422**。

- 请求头：`Content-Type: application/json`
- 请求体（所有顶层字段与子字段均可选；最小合法请求体为 `{}`）：

```json
{
  "default_engine": "auto",
  "language": "zh",
  "local_model": "base",
  "cloud_asr": {
    "base_url": "https://api.example.com/v1/",
    "model": "whisper-1",
    "api_key": "sk-example-1234567890abcd"
  },
  "llm": {
    "enabled": true,
    "base_url": "https://api.example.com/v1",
    "model": "gpt-4o-mini",
    "api_key": ""
  },
  "max_upload_mb": 100
}
```

字段与校验：

| 字段 | 类型 | 校验/语义 |
|---|---|---|
| `default_engine` | string | 必须 ∈ `auto|local|cloud|demo`，否则 422 |
| `language` | string | 必须 ∈ `auto|zh|en|ja|ko|yue`，否则 422 |
| `local_model` | string | 必须 ∈ `tiny|base|small|medium|large-v3`，否则 422 |
| `cloud_asr.base_url` | string | `""` 或 `http://`/`https://` 开头且 ≤300 字符；保存时去除尾部所有 `/`；不合法 → 422 |
| `cloud_asr.model` | string | 非空、≤100 字符（`strip()` 后）；否则 422 |
| `cloud_asr.api_key` | string \| null | **缺省或 `null` → 保持不变**；`""` → 清除已保存的 Key；非空 → `strip()` 后须 1–512 字符且不含换行/控制字符，否则 422；保存后不可读回明文 |
| `llm.enabled` | bool | 是否启用 AI 摘要 |
| `llm.base_url` | string | 同 `cloud_asr.base_url` |
| `llm.model` | string | 同 `cloud_asr.model` |
| `llm.api_key` | string \| null | 同 `cloud_asr.api_key` |
| `max_upload_mb` | int | 1–1024 的整数（浮点/字符串数字/越界 → 422） |

- 响应 `200`：与 `GET /api/settings` 完全相同的结构（Key 仅掩码）。
- 生效时机：`default_engine`/`language`/`local_model` 影响**之后入队或出队开始处理**的任务（已入队的 `auto` 任务在出队时按最新设置解析）；`llm.*` 在摘要阶段读取最新值；`max_upload_mb` 对之后的 `POST /api/jobs` 立即生效。
- 错误示例 `422`：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "请求参数校验失败",
    "details": [
      {"field": "max_upload_mb", "reason": "Input should be less than or equal to 1024"}
    ]
  }
}
```

- 状态码：`200`、`422 VALIDATION_ERROR`、`500 INTERNAL_ERROR`。

---

### 3.4 `POST /api/jobs`

上传一个音频文件并创建转写任务（一个请求 = 一个通话录音文件；批量由前端多次调用编排）。

- 请求头：`Content-Type: multipart/form-data`
- 表单字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | 文件（二进制） | 是 | 音频文件；扩展名白名单（不区分大小写）：`.wav .mp3 .m4a .amr .aac .flac .ogg .opus .wma .mp4 .webm`；大小 1 字节 ～ `max_upload_mb` MB |
| `title` | string | 否 | 标题；缺省/空白 → 取文件名去扩展名；`strip()` 后截断至 120 字符 |
| `engine` | string | 否 | 本任务引擎覆盖：`auto|local|cloud|demo`；缺省 → 取当前设置 `default_engine`；非法值 → 422 |
| `language` | string | 否 | 本任务语言覆盖：`auto|zh|en|ja|ko|yue`；缺省 → 取当前设置 `language`；非法值 → 422 |

- 处理逻辑（顺序）：
  1. 校验 `engine`/`language`/`title` → 不合法 422 `VALIDATION_ERROR`。
  2. 校验 `file` 存在（缺失 → 422 `VALIDATION_ERROR`，`details` 指出 `file` 字段）；扩展名不在白名单 → 415 `UNSUPPORTED_FILE_TYPE`。
  3. 分块读取文件（每块 1 MiB）落盘至 `data/uploads/{job_id}/audio{ext}`；累计字节数 > `max_upload_mb * 1024 * 1024` → 立即中止、删除半成品、返回 413 `FILE_TOO_LARGE`；写入 0 字节 → 400 `EMPTY_FILE`。
  4. 写入 `jobs`（`status="queued"`, `stage="queued"`, `stage_message="排队等待中"`, `progress=0`, `engine_requested`, `is_demo=false`）并入队。
  5. 返回 202 与 JobDetail。

- 请求示例：

```bash
curl -X POST "http://127.0.0.1:8765/api/jobs" \
  -F "file=@C:/calls/客服通话_20261223.wav" \
  -F "title=12月23日宽带故障回访" \
  -F "engine=auto" \
  -F "language=zh"
```

- 响应 `202 Accepted`（定位头 `Location: /api/jobs/{id}` 建议附带）：

```json
{
  "id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8",
  "title": "12月23日宽带故障回访",
  "original_filename": "客服通话_20261223.wav",
  "file_ext": ".wav",
  "file_size": 1920444,
  "duration_ms": null,
  "duration_sec": null,
  "channels": null,
  "sample_rate": null,
  "audio_mode": null,
  "status": "queued",
  "stage": "queued",
  "stage_message": "排队等待中",
  "progress": 0,
  "engine_requested": "auto",
  "engine_used": null,
  "is_demo": false,
  "language": null,
  "error_code": null,
  "error_message": null,
  "created_at": "2026-12-23T10:31:02Z",
  "updated_at": "2026-12-23T10:31:02Z",
  "started_at": null,
  "completed_at": null,
  "segment_count": 0,
  "char_count": 0,
  "speakers": [],
  "summary": null,
  "segments": []
}
```

- 错误示例：
  - `415`：

```json
{
  "error": {
    "code": "UNSUPPORTED_FILE_TYPE",
    "message": "不支持的文件类型：.txt，请上传 wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等音频文件",
    "details": null
  }
}
```

  - `413`：

```json
{
  "error": {
    "code": "FILE_TOO_LARGE",
    "message": "文件超过 200 MB 上限，请压缩或裁剪后重试",
    "details": null
  }
}
```

  - `400`：

```json
{
  "error": {
    "code": "EMPTY_FILE",
    "message": "文件为空，无法上传",
    "details": null
  }
}
```

  - `422`（缺少 file 字段）：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "请求参数校验失败",
    "details": [
      {"field": "file", "reason": "Field required"}
    ]
  }
}
```

- 状态码：`202`、`400 EMPTY_FILE`、`413 FILE_TOO_LARGE`、`415 UNSUPPORTED_FILE_TYPE`、`422 VALIDATION_ERROR`、`500 INTERNAL_ERROR`。

---

### 3.5 `GET /api/jobs`

任务列表：分页 + 关键词搜索 + 状态筛选。排序固定：`created_at DESC, id DESC`。

- 查询参数：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `page` | int | 否 | `1` | 页码，≥ 1；非法（非整数或 <1）→ 422 |
| `page_size` | int | 否 | `10` | 每页条数，1–50；越界 → 422 |
| `status` | string | 否 | 无 | `queued|processing|completed|failed`；缺省或空串 = 全部；其他值 → 422 |
| `q` | string | 否 | 无 | 关键词（`strip()` 后 0–100 字符；超长 → 422；空串等同不传）。对 `title`、`original_filename`、`transcript_text` 做包含匹配（`LIKE %q%`，转义 `%`、`_`、`\`）；ASCII 大小写不敏感 |

- 请求示例：`GET /api/jobs?page=1&page_size=10&status=completed&q=退款`
- 响应 `200`：

```json
{
  "items": [
    {
      "id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8",
      "title": "客服通话_20261223",
      "original_filename": "客服通话_20261223.wav",
      "file_ext": ".wav",
      "file_size": 1920444,
      "duration_ms": 60000,
      "channels": 2,
      "audio_mode": "dual",
      "status": "completed",
      "stage": "done",
      "progress": 100,
      "engine_used": "demo",
      "is_demo": true,
      "summary_source": "rule",
      "error_code": null,
      "speaker_count": 2,
      "segment_count": 16,
      "created_at": "2026-12-23T10:31:02Z",
      "updated_at": "2026-12-23T10:31:02Z",
      "completed_at": "2026-12-23T10:31:02Z"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 10,
  "pages": 1
}
```

- 空结果：

```json
{"items": [], "total": 0, "page": 1, "page_size": 10, "pages": 0}
```

- 错误示例 `422`（非法 status）：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "请求参数校验失败",
    "details": [
      {"field": "status", "reason": "Input should be 'queued', 'processing', 'completed' or 'failed'"}
    ]
  }
}
```

- 状态码：`200`、`422 VALIDATION_ERROR`、`500 INTERNAL_ERROR`。

---

### 3.6 `GET /api/jobs/{id}`

- 路径参数：`id`（任务 ID）。
- 响应 `200`（已完成的双声道 demo 任务示例）：

```json
{
  "id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8",
  "title": "客服通话_20261223",
  "original_filename": "客服通话_20261223.wav",
  "file_ext": ".wav",
  "file_size": 1920444,
  "duration_ms": 60000,
  "duration_sec": 60.0,
  "channels": 2,
  "sample_rate": 8000,
  "audio_mode": "dual",
  "status": "completed",
  "stage": "done",
  "stage_message": "转写完成",
  "progress": 100,
  "engine_requested": "auto",
  "engine_used": "demo",
  "is_demo": true,
  "language": "zh",
  "error_code": null,
  "error_message": null,
  "created_at": "2026-12-23T10:31:02Z",
  "updated_at": "2026-12-23T10:31:02Z",
  "started_at": "2026-12-23T10:31:02Z",
  "completed_at": "2026-12-23T10:31:02Z",
  "segment_count": 16,
  "char_count": 402,
  "speakers": [
    {
      "speaker_id": "spk0",
      "name": "坐席",
      "default_name": "坐席",
      "role": "agent",
      "channel": 0,
      "renamed": false,
      "segment_count": 8
    },
    {
      "speaker_id": "spk1",
      "name": "客户",
      "default_name": "客户",
      "role": "customer",
      "channel": 1,
      "renamed": false,
      "segment_count": 8
    }
  ],
  "summary": {
    "summary": "本次通话时长 01:00，共 16 段发言（坐席 8 段 / 客户 8 段），内容主要围绕账单、套餐等主题展开。识别到 4 项待跟进/待办事项。",
    "key_points": [
      "好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。",
      "您反映的套餐费用问题我已经记录下来了，稍后会为您提交核查。",
      "建议您先检查一下宽带设备的指示灯状态，我稍后为您安排远程检测。"
    ],
    "action_items": [
      "坐席：好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。",
      "客户：好的，那麻烦你帮我查一下订单编号，我这边报给你。"
    ],
    "keywords": ["账单", "套餐", "扣费", "费用", "宽带", "退款"],
    "source": "rule",
    "generated_at": "2026-12-23T10:31:02Z"
  },
  "segments": [
    {
      "index": 0,
      "start": 0.0,
      "end": 3.64,
      "speaker_id": "spk0",
      "speaker_name": "坐席",
      "role": "agent",
      "channel": 0,
      "text": "好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。"
    },
    {
      "index": 1,
      "start": 4.02,
      "end": 7.71,
      "speaker_id": "spk1",
      "speaker_name": "客户",
      "role": "customer",
      "channel": 1,
      "text": "我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。"
    },
    {
      "index": 2,
      "start": 8.13,
      "end": 11.4,
      "speaker_id": "spk0",
      "speaker_name": "坐席",
      "role": "agent",
      "channel": 0,
      "text": "您反映的套餐费用问题我已经记录下来了，稍后会为您提交核查。"
    }
  ]
}
```

> 示例中的摘要文案与文本为演示格式，实际内容由 DESIGN §7.4 / §7.7 的确定性算法生成；测试不得断言具体台词与时间，只断言结构与不变量。

- 错误示例 `404`：

```json
{
  "error": {
    "code": "JOB_NOT_FOUND",
    "message": "任务不存在或已被删除",
    "details": null
  }
}
```

- 状态码：`200`、`404 JOB_NOT_FOUND`、`500 INTERNAL_ERROR`。
- `id` 格式不合法（非 32 位十六进制）同样按 `404 JOB_NOT_FOUND` 处理。

---

### 3.7 `DELETE /api/jobs/{id}`

删除任务及其数据库记录与磁盘文件（`uploads/{id}/`、`work/{id}/`）。

- 规则：
  - `queued` / `completed` / `failed` → 删除成功；`queued` 任务若已被工作线程取走但尚未置为 `processing` 的情况按「不存在则跳过」处理，不报错。
  - `processing` → 409 `JOB_BUSY`。
  - 不存在 → 404 `JOB_NOT_FOUND`。
- 响应 `200`：

```json
{
  "deleted": true,
  "job_id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8"
}
```

- 错误示例 `409`：

```json
{
  "error": {
    "code": "JOB_BUSY",
    "message": "任务正在处理中，暂不能删除，请稍后再试",
    "details": null
  }
}
```

- 状态码：`200`、`404 JOB_NOT_FOUND`、`409 JOB_BUSY`、`500 INTERNAL_ERROR`。

---

### 3.8 `POST /api/jobs/{id}/retry`

重试一个失败任务。

- 请求体：无（可为空；不接受非空 body）。
- 规则：
  - 仅 `status == "failed"` 允许；`queued`/`processing`/`completed` → 409 `JOB_NOT_RETRYABLE`；不存在 → 404 `JOB_NOT_FOUND`。
  - 重置：`status="queued"`、`stage="queued"`、`stage_message="已重新排队"`、`progress=0`、`error_code=null`、`error_message=null`、`engine_used=null`、`is_demo=false`、`started_at=null`、`completed_at=null`、`language=null`、`summary_json=null`、`transcript_text=""`；删除该任务旧的 `segments` 与 `speakers` 行；清理 `work/{id}/`；保留 `engine_requested`（若为 `auto`，出队时按当时最新设置重新解析）、`title`、原始文件与元信息（`duration_ms` 等保留，出队后重新探测覆盖）。
  - 重新入队；`updated_at = now`。
- 响应 `202`：重置后的 JobDetail（`status="queued"`, `progress=0`, `segments=[]`, `speakers=[]`, `summary=null`）。

```json
{
  "id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8",
  "title": "客服通话_20261223",
  "original_filename": "客服通话_20261223.wav",
  "file_ext": ".wav",
  "file_size": 1920444,
  "duration_ms": 60000,
  "duration_sec": 60.0,
  "channels": 2,
  "sample_rate": 8000,
  "audio_mode": "dual",
  "status": "queued",
  "stage": "queued",
  "stage_message": "已重新排队",
  "progress": 0,
  "engine_requested": "local",
  "engine_used": null,
  "is_demo": false,
  "language": null,
  "error_code": null,
  "error_message": null,
  "created_at": "2026-12-23T10:31:02Z",
  "updated_at": "2026-12-23T10:35:40Z",
  "started_at": null,
  "completed_at": null,
  "segment_count": 0,
  "char_count": 0,
  "speakers": [],
  "summary": null,
  "segments": []
}
```

- 错误示例 `409`：

```json
{
  "error": {
    "code": "JOB_NOT_RETRYABLE",
    "message": "仅失败的任务可以重试",
    "details": null
  }
}
```

- 状态码：`202`、`404 JOB_NOT_FOUND`、`409 JOB_NOT_RETRYABLE`、`500 INTERNAL_ERROR`。

---

### 3.9 `PATCH /api/jobs/{id}/speakers`

修改说话人展示名。改名立即影响 `speakers[].name`、所有 `segments[].speaker_name`、导出文件名内文与本接口响应。

- 请求头：`Content-Type: application/json`
- 请求体：

```json
{
  "speakers": [
    {"speaker_id": "spk0", "name": "张顾问"}
  ]
}
```

| 字段 | 类型 | 必填 | 校验 |
|---|---|---|---|
| `speakers` | array\<object\> | 是 | 长度 1–2；不能为空数组；未知字段 → 422 |
| `speakers[].speaker_id` | string | 是 | 必须属于该任务现有说话人（`spk0` / `spk1`，单声道仅 `spk0`）；不存在或重复 → 422 `INVALID_SPEAKER` |
| `speakers[].name` | string | 是 | `strip()` 后 1–20 个字符；不得包含换行、制表符或其他控制字符；不合法 → 422 `INVALID_SPEAKER`；允许与默认名相同或与另一说话人同名（不做唯一性限制，仅去首尾空白） |

- 规则：仅 `status == "completed"` 允许改名（其他状态 → 409 `JOB_NOT_EDITABLE`）；不存在 → 404 `JOB_NOT_FOUND`。只更新请求中出现的说话人；未出现的保持不变。
- 响应 `200`：

```json
{
  "job_id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8",
  "speakers": [
    {
      "speaker_id": "spk0",
      "name": "张顾问",
      "default_name": "坐席",
      "role": "agent",
      "channel": 0,
      "renamed": true,
      "segment_count": 8
    },
    {
      "speaker_id": "spk1",
      "name": "客户",
      "default_name": "客户",
      "role": "customer",
      "channel": 1,
      "renamed": false,
      "segment_count": 8
    }
  ]
}
```

- 响应中 `speakers` 为改名后的**完整**说话人列表（按 `channel` 升序），元素结构同 Speaker 对象。
- 错误示例 `422`（说话人不存在）：

```json
{
  "error": {
    "code": "INVALID_SPEAKER",
    "message": "说话人不存在：spk9",
    "details": null
  }
}
```

- 错误示例 `422`（名字非法）：

```json
{
  "error": {
    "code": "INVALID_SPEAKER",
    "message": "说话人名称需为 1–20 个字符，且不能包含换行或控制字符",
    "details": null
  }
}
```

- 错误示例 `409`：

```json
{
  "error": {
    "code": "JOB_NOT_EDITABLE",
    "message": "任务完成后才能修改说话人名称",
    "details": null
  }
}
```

- 状态码：`200`、`404 JOB_NOT_FOUND`、`409 JOB_NOT_EDITABLE`、`422 INVALID_SPEAKER / VALIDATION_ERROR`、`500 INTERNAL_ERROR`。

---

### 3.10 `GET /api/jobs/{id}/export?format=txt|srt|md|docx|json`

按当前数据库状态即时生成导出文件并以附件返回。

- 查询参数：

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `format` | string | 否 | `txt` | `txt` \| `srt` \| `md` \| `docx` \| `json`（大小写敏感，仅小写）；其他值 → 400 `INVALID_EXPORT_FORMAT` |

- 前置条件：任务必须 `status == "completed"`；否则 409 `EXPORT_NOT_READY`（`queued`/`processing`/`failed` 均同）；不存在 → 404 `JOB_NOT_FOUND`。
- 响应头约定（`200`）：

| format | Content-Type | 扩展名 `ext` |
|---|---|---|
| `txt` | `text/plain; charset=utf-8` | `txt` |
| `srt` | `application/x-subrip; charset=utf-8` | `srt` |
| `md` | `text/markdown; charset=utf-8` | `md` |
| `docx` | `application/vnd.openxmlformats-officedocument.wordprocessingml.document` | `docx` |
| `json` | `application/json; charset=utf-8` | `json` |

- 统一响应头：`Content-Length`、`Cache-Control: no-store`、`Content-Disposition`（见下）。

**文件名与 `Content-Disposition` 规则**

- `display_slug`：取 `job.title` 清洗后截断——删除控制字符，将 `\ / : * ? " < > |` 及连续空白替换为 `_`，去掉首尾 `_` 与 `.`，截断到 60 个字符；清洗后为空则用 `callscribe`。
- `asc_name = f"callscribe-{job_id[:8]}.{ext}"`（纯 ASCII，用作 `filename=`）。
- `utf8_name = f"{display_slug}-{job_id[:8]}.{ext}"`（UTF-8，用作 `filename*=`，按 RFC 5987 百分号编码，`quote(utf8_name, safe="")`）。
- 响应头**必须**形如：

```
Content-Disposition: attachment; filename="callscribe-3f9c2a7e.txt"; filename*=UTF-8''%E5%AE%A2%E6%9C%8D%E9%80%9A%E8%AF%9D_20261223-3f9c2a7e.txt
```

> `filename` 段为 ASCII 兜底（旧客户端/下载器识别），`filename*` 段为 UTF-8 真实文件名（浏览器优先采用）。例如标题 `客服通话_20261223`、`job_id[:8] = 3f9c2a7e`、`ext = txt` 时，浏览器保存的文件名为 `客服通话_20261223-3f9c2a7e.txt`。

**各格式内容规范**

**TXT**（UTF-8 无 BOM，换行 `\n`）：

```
CallScribe 通话转写记录
标题：客服通话_20261223
原始文件：客服通话_20261223.wav
转写时间：2026-12-23T10:31:02Z
时长：01:00
引擎：demo（演示引擎，非真实语音识别结果）
【演示数据】以下内容由演示引擎生成，非真实语音识别结果。

[00:00] 坐席：好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。
[00:04] 客户：我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。
```

- 头部固定 6 行：`CallScribe 通话转写记录`、`标题：{title}`、`原始文件：{original_filename}`、`转写时间：{completed_at}`（ISO 8601 UTC 原值）、`时长：{ts}`（`mm:ss` 或 `h:mm:ss`）、`引擎：{...}`。
  - `is_demo=true`：引擎行为 `引擎：demo（演示引擎，非真实语音识别结果）`，并追加第 7 行 `【演示数据】以下内容由演示引擎生成，非真实语音识别结果。`
  - `engine_used="local"`：`引擎：local（本地 faster-whisper）`；`engine_used="cloud"`：`引擎：cloud（云端 ASR）`；两者均无第 7 行。
- 头部后空一行，每个分段一行：`[{ts}] {speaker_name}：{text}`。`{ts}` 统一规则（适用于 TXT/MD/DOCX 的正文时间戳）：时长 < 1 小时用 `mm:ss`（如 `[00:00]`、`[00:04]`、`[01:00]`）；≥ 1 小时用 `h:mm:ss`（如 `[1:02:05]`）。

**SRT**（UTF-8，换行 `\n`，块间空行，序号从 1 连续递增，时间格式固定 `HH:MM:SS,mmm --> HH:MM:SS,mmm`）：

```
1
00:00:00,000 --> 00:00:01,000
【演示数据】本字幕由演示引擎生成，非真实语音识别结果

2
00:00:00,000 --> 00:00:03,640
坐席：好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。

3
00:00:04,020 --> 00:00:07,710
客户：我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。
```

- 非 demo 任务**没有**提示 cue：首条 cue 序号为 1，对应 `segments[0]`。
- demo 任务：第 1 条为提示 cue（`1` / `00:00:00,000 --> 00:00:01,000` / `【演示数据】本字幕由演示引擎生成，非真实语音识别结果`），转写分段从序号 2 开始。
- 第 k 条分段 cue 的文本行固定为单行 `{speaker_name}：{text}`（段内不换行，文本中的换行替换为空格）；时间由 `start`/`end` 秒换算毫秒（`round(sec * 1000)`）后格式化为 `HH:MM:SS,mmm`。若分段数超过 0 且末尾为 0 时长，按原值输出（不修正）。

**Markdown（`.md`）**：

```markdown
# 客服通话_20261223

> ⚠️ **演示数据**：本文件由演示引擎生成，非真实语音识别结果。

| 项目 | 内容 |
|---|---|
| 原始文件 | 客服通话_20261223.wav |
| 转写时间 | 2026-12-23T10:31:02Z |
| 时长 | 01:00 |
| 声道 | 2 声道（双声道） |
| 引擎 | demo（演示引擎） |
| 摘要来源 | 规则摘要 |

## 摘要

本次通话时长 01:00，共 16 段发言（坐席 8 段 / 客户 8 段），内容主要围绕账单、套餐等主题展开。识别到 4 项待跟进/待办事项。

### 关键要点

- 好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。
- 您反映的套餐费用问题我已经记录下来了，稍后会为您提交核查。

### 待办事项

- [ ] 坐席：好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。
- [ ] 客户：好的，那麻烦你帮我查一下订单编号，我这边报给你。

### 关键词

`账单` `套餐` `扣费` `费用` `宽带` `退款`

## 转写全文

**[00:00] 坐席**：好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。

**[00:04] 客户**：我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。
```

- `> ⚠️ ...` 引用块仅 `is_demo=true` 时输出（位置在标题之后、元信息表之前）；`摘要来源` 行：`summary.source == "llm"` → `AI 摘要`，否则 `规则摘要`（有 `fallback_reason` 时写 `规则摘要（AI 不可用已回退）`）。
- `关键要点` / `待办事项` 为空数组时分别输出一行 `暂无要点` / `未识别到明确待办事项`；`关键词` 用反引号 chips，空格分隔。
- 转写全文每段一个段落：`**[{ts}] {speaker_name}**：{text}`，段间空行。

**Word（`.docx`）**（`python-docx` 生成，可被 `docx.Document` 正常打开）：

- 段落顺序：
  1. 标题：`Heading 0`（Title 样式）文本 `{title}`。
  2. `is_demo=true` 时：加粗段落 `演示数据：本文件由演示引擎生成，非真实语音识别结果。`（字体颜色 `B8651B`）。
  3. 元信息段落（每项一行，标签加粗 + 值）：`原始文件`、`转写时间`、`时长`、`声道`（`2 声道（双声道）` / `1 声道（单声道）`）、`引擎`、`摘要来源`。
  4. `Heading 1`「摘要」→ 正文段落 `summary.summary`。
  5. `Heading 2`「关键要点」→ 每个要点一个 `List Bullet` 段落（空则「暂无要点」）。
  6. `Heading 2`「待办事项」→ 每个待办一个 `List Bullet` 段落（空则「未识别到明确待办事项」）。
  7. `Heading 2`「关键词」→ 一个段落：关键词以 `、` 连接。
  8. `Heading 1`「转写全文」→ 每个分段一个段落：`[{ts}] {speaker_name}：{text}`（`ts` 规则同 TXT；说话人名可加粗 run）。
- 文档默认样式即可，无需自定义字体；不设置页眉页脚/图片。

**JSON**（UTF-8，`ensure_ascii=False` 输出中文原文；`Content-Type: application/json; charset=utf-8`）：

```json
{
  "schema_version": "1.0",
  "exported_at": "2026-12-23T10:40:00Z",
  "app": {
    "name": "CallScribe",
    "version": "0.1.0"
  },
  "notice": "本文件由演示引擎生成，非真实语音识别结果",
  "job": {
    "id": "3f9c2a7e8b1d4c6fa0e2d9b7c5a1f3e8",
    "title": "客服通话_20261223",
    "original_filename": "客服通话_20261223.wav",
    "file_ext": ".wav",
    "file_size": 1920444,
    "duration_ms": 60000,
    "duration_sec": 60.0,
    "channels": 2,
    "sample_rate": 8000,
    "audio_mode": "dual",
    "status": "completed",
    "stage": "done",
    "stage_message": "转写完成",
    "progress": 100,
    "engine_requested": "auto",
    "engine_used": "demo",
    "is_demo": true,
    "language": "zh",
    "error_code": null,
    "error_message": null,
    "created_at": "2026-12-23T10:31:02Z",
    "updated_at": "2026-12-23T10:31:02Z",
    "started_at": "2026-12-23T10:31:02Z",
    "completed_at": "2026-12-23T10:31:02Z",
    "segment_count": 16,
    "char_count": 402,
    "speakers": [
      {"speaker_id": "spk0", "name": "坐席", "default_name": "坐席", "role": "agent", "channel": 0, "renamed": false, "segment_count": 8},
      {"speaker_id": "spk1", "name": "客户", "default_name": "客户", "role": "customer", "channel": 1, "renamed": false, "segment_count": 8}
    ],
    "summary": {
      "summary": "本次通话时长 01:00，共 16 段发言（坐席 8 段 / 客户 8 段），内容主要围绕账单、套餐等主题展开。识别到 4 项待跟进/待办事项。",
      "key_points": ["好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。"],
      "action_items": ["坐席：好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。"],
      "keywords": ["账单", "套餐", "扣费", "费用", "宽带", "退款"],
      "source": "rule",
      "generated_at": "2026-12-23T10:31:02Z"
    },
    "segments": [
      {
        "index": 0,
        "start": 0.0,
        "end": 3.64,
        "speaker_id": "spk0",
        "speaker_name": "坐席",
        "role": "agent",
        "channel": 0,
        "text": "好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。"
      }
    ]
  }
}
```

- `job` 与 `GET /api/jobs/{id}` 的 JobDetail **结构完全一致**（字段集合相同，含 `segments` 与 `summary`）；`notice`：`is_demo=true` → `"本文件由演示引擎生成，非真实语音识别结果"`，否则 `null`；`exported_at` 为导出时刻 UTC 时间。

- 错误示例 `400`：

```json
{
  "error": {
    "code": "INVALID_EXPORT_FORMAT",
    "message": "不支持的导出格式：pdf（可选：txt、srt、md、docx、json）",
    "details": null
  }
}
```

- 错误示例 `409`：

```json
{
  "error": {
    "code": "EXPORT_NOT_READY",
    "message": "任务尚未完成，暂不能导出",
    "details": null
  }
}
```

- 状态码：`200`、`400 INVALID_EXPORT_FORMAT`、`404 JOB_NOT_FOUND`、`409 EXPORT_NOT_READY`、`500 INTERNAL_ERROR`。

---

### 3.11 `GET /api/stats`

历史记录页统计（一次性全量聚合，基于整库，不受 `GET /api/jobs` 的筛选影响）。

- 请求参数：无
- 响应 `200`：

```json
{
  "total_jobs": 12,
  "queued_jobs": 0,
  "processing_jobs": 1,
  "completed_jobs": 9,
  "failed_jobs": 2,
  "total_duration_ms": 5400000,
  "completed_duration_ms": 4800000,
  "total_segments": 180,
  "demo_jobs": 7,
  "local_jobs": 0,
  "cloud_jobs": 0,
  "summary_rule": 8,
  "summary_llm": 1,
  "generated_at": "2026-12-23T10:45:00Z"
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `total_jobs` | int | 全部任务数（所有状态） |
| `queued_jobs` / `processing_jobs` / `completed_jobs` / `failed_jobs` | int | 各状态任务数；四者之和 = `total_jobs` |
| `total_duration_ms` | int | 所有任务 `duration_ms` 之和（`NULL` 视为 0） |
| `completed_duration_ms` | int | `status='completed'` 任务的 `duration_ms` 之和 |
| `total_segments` | int | 所有任务的分段总数（`segments` 表行数） |
| `demo_jobs` / `local_jobs` / `cloud_jobs` | int | 按 `engine_used` 统计的任务数（未开始处理的 `engine_used IS NULL` 不计入三者） |
| `summary_rule` / `summary_llm` | int | 已完成任务中 `summary.source` 为 `rule` / `llm` 的数量 |
| `generated_at` | string | 统计生成时间（ISO 8601 UTC） |

- 空库示例：`{"total_jobs":0,"queued_jobs":0,"processing_jobs":0,"completed_jobs":0,"failed_jobs":0,"total_duration_ms":0,"completed_duration_ms":0,"total_segments":0,"demo_jobs":0,"local_jobs":0,"cloud_jobs":0,"summary_rule":0,"summary_llm":0,"generated_at":"2026-12-23T10:45:00Z"}`
- 状态码：`200`、`500 INTERNAL_ERROR`。

---

## 4. 静态资源（非 API，约定）

| 方法与路径 | 行为 |
|---|---|
| `GET /` | 返回 `web/index.html`（`text/html; charset=utf-8`，`Cache-Control: no-cache`） |
| `GET /static/{path}` | 返回 `web/static/` 下对应文件（`web/static/css/app.css` → `/static/css/app.css`；`web/static/js/app.js` → `/static/js/app.js`）；文件不存在 404 |
| 其他非 `/api/` 路径 | 返回 404（不需要 SPA 回退，前端使用 hash 路由） |

---

## 5. 客户端调用速查（frontend-implementer）

| 页面动作 | 调用 |
|---|---|
| 应用启动 | `GET /api/health` + `GET /api/settings`（并行，失败不阻塞渲染） |
| 工作台队列加载/刷新/轮询 | `GET /api/jobs?page=1&page_size=20` |
| 上传单个文件 | `POST /api/jobs`（`FormData`: `file`，可选 `engine`/`language`/`title`）；并发上限 2 |
| 详情加载/轮询 | `GET /api/jobs/{id}`（`status` 为 `queued`/`processing` 时每 800 ms） |
| 详情导出 | `<a href="/api/jobs/{id}/export?format={txt|srt|md|docx|json}" download>`（仅 `completed` 可用） |
| 详情重试 | `POST /api/jobs/{id}/retry` |
| 详情删除 | `DELETE /api/jobs/{id}`（先弹确认模态） |
| 说话人改名 | `PATCH /api/jobs/{id}/speakers`，body `{"speakers":[{"speaker_id":"spk0","name":"新名字"}]}` |
| 历史统计 | `GET /api/stats` |
| 历史列表 | `GET /api/jobs?page={p}&page_size=10&status={status}&q={q}`（空参数不传） |
| 历史重试/删除 | 同详情重试/删除；成功后刷新 `/api/stats` 与当前列表 |
| 设置加载 | `GET /api/settings`（含 `options` 与 `engine_status`） |
| 设置保存 | `PUT /api/settings`，仅提交变更字段；`api_key` 仅在用户输入新值（提交新值）或点击清除（提交 `""`）时携带 |

**前端必须处理的接口错误**：`POST /api/jobs` 的 413/415/400/422（按 `error.message` 展示在队列项或 Toast）；`GET /api/jobs/{id}` 的 404（详情区「任务不存在或已被删除」）；`PATCH speakers` 的 409/422（Toast + 保持编辑态）；`DELETE` 的 409（Toast）；`export` 的 409/400（下载链接被禁用时正常不会触发；若触发，浏览器会显示 JSON，属可接受降级）。
