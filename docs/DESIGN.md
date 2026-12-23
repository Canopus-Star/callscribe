# CallScribe 产品与技术设计文档（DESIGN）

> 版本：v1.0（2026-12-23，task-001 冻结合同）
> 读者：backend-implementer、frontend-implementer、test-writer、verifier、code-reviewer
> 配套文档：[`docs/API.md`](API.md)（接口契约，字段级定义以 API.md 为准；本文档定义行为、算法与视觉）
> 约定：本文中「必须」为验收项，「建议」为可选优化；所有实现细节若与本文字面冲突，以本文字面为准。

---

## 1. 产品定位与用户场景

### 1.1 一句话定位

**CallScribe** 是一款运行在本机的「通话录音转写工作台」：把一段或一批通话录音变成可读、可检索、可导出的通话记录（转写稿 + 摘要 + 要点 + 待办），全程数据留在本地。

### 1.2 目标用户与场景

| 用户 | 场景 | 关键诉求 |
|---|---|---|
| 客服主管 / 质检专员 | 每天抽检坐席通话录音，整理纪要 | 批量上传、自动区分坐席与客户、要点与待办一目了然、导出 Word/Markdown 上报 |
| 电销 / 售后坐席 | 回听自己的通话并留档 | 上传即转写、按说话人回看、复制文本 |
| 个人用户 / 小微团队 | 少量重要通话需要文字存档 | 本机运行、不强制联网、一键导出 |

### 1.3 核心价值主张（UI 需要传达的三件事）

1. **说话人分轨**：双声道录音自动把「声道 0 → 坐席 / 声道 1 → 客户」分轨转写并按时间轴合并；单声道录音标记为「说话人 1」。
2. **转写即纪要**：任务完成后自动产出摘要、关键要点、待办事项与关键词，支持 AI 摘要与规则摘要两种来源并明确标注。
3. **三引擎可插拔、离线可用**：本地 faster-whisper / OpenAI 兼容云端 ASR / 离线演示引擎（demo），按 auto 规则自动解析；任何引擎不可用时应用仍可正常启动并给出原因与启用指引。

### 1.4 诚信标注原则（贯穿全产品，必须实现）

- 凡是**演示引擎**产出的内容（转写、摘要、导出文件），必须带显著标注「演示数据 / 演示引擎生成内容，非真实语音识别结果」，具体标注点见 §11。
- 凡是 **规则摘要** 或 **LLM 摘要**，在摘要卡片右上角显示来源标签；LLM 失败回退时必须显示「规则摘要（AI 摘要不可用，已回退）」。

---

## 2. 信息架构与路由

### 2.1 顶层导航（固定三项）

| 导航项 | hash 路由 | 说明 |
|---|---|---|
| 工作台 | `#/workbench`、`#/workbench/{jobId}` | 上传 + 任务队列 + 任务详情（转写/摘要/说话人/导出） |
| 历史记录 | `#/history` | 全量任务列表：搜索、状态筛选、分页、查看、重试、删除 |
| 设置 | `#/settings` | 默认引擎、语言、本地模型、云端 ASR、AI 摘要、上传上限、引擎状态与启用指引 |

### 2.2 路由规则（前端必须遵守）

- 纯 **hash 路由**，不使用 History API（服务端不需要为子路径做回退）。
- 合法路由仅四个：`#/workbench`、`#/workbench/{jobId}`、`#/history`、`#/settings`。
- 空 hash、`#`、`#/`、无法识别的路由 → `location.replace('#/workbench')`。
- `{jobId}` 为 32 位十六进制字符串（`[0-9a-f]{32}`）；不匹配该格式时按「任务不存在」处理（仍渲染详情区错误态，不跳转）。
- verifier 会直接访问 `http://127.0.0.1:<port>/#/workbench/<jobId>`（全新浏览器上下文、无历史状态）；因此**详情页必须仅凭 jobId 调 `GET /api/jobs/{jobId}` 完整渲染**，不得依赖「先上传/先点击」产生的内存状态。
- 首次进入任一路由都先请求 `GET /api/health` 与 `GET /api/settings`（失败不阻塞页面渲染，顶栏降级显示「服务不可用」）。

### 2.3 全局轮询策略（前端）

| 位置 | 轮询对象 | 间隔 | 停止条件 |
|---|---|---|---|
| 工作台左侧队列 | `GET /api/jobs?page=1&page_size=20` | 1500 ms | 列表中不存在 `queued`/`processing` 任务时暂停 |
| 工作台详情区（`#/workbench/{jobId}`） | `GET /api/jobs/{jobId}` | 800 ms | 任务进入 `completed`/`failed`，或 404/离开路由 |
| 历史记录页 | `GET /api/jobs?...`（当前查询） | 2000 ms | 当前页无 `queued`/`processing` 任务时暂停 |

- 上传完成后立刻刷新队列并跳转到 `#/workbench/{jobId}`（批量时跳转到第一个成功的任务）。
- 轮询失败（网络错误/5xx）不弹窗轰炸：静默重试；连续 3 次失败后暂停轮询并在对应区域显示内联错误条（含「重试」按钮）。
- `document.hidden` 为真时轮询间隔放宽到 3 倍（可选优化，不影响验收）。

---

## 3. 页面设计

### 3.0 全局框架（App Shell）

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ [logo] CallScribe  通话录音转写工作台    工作台   历史记录   设置        [● 演示模式] [引擎：演示] │ 56px
├──────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                      │
│   内容区：max-width 1360px，左右 padding 32px，上下 padding 24px                         │
│                                                                                      │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

- **左上品牌区**：内联 SVG logo（圆角方形底 `--brand`，内部为声波竖条 + 文档折角，白色描边，24×24）+ 文字「CallScribe」（17px/700，`--ink`）+ 副标题「通话录音转写工作台」（12px，`--ink-3`，与主标题间隔 8px，窄屏 <1180px 时隐藏副标题）。
- **导航**：三项水平排列，胶囊形（高度 36px，padding 0 14px，圆角 8px）。激活项：底色 `--brand-soft`，文字 `--brand-ink`，600 字重；未激活：`--ink-2`，hover 底色 `--surface-3`。`#/workbench` 与 `#/workbench/{jobId}` 均高亮「工作台」。用 `<a href="#/...">` 实现。
- **右侧状态区**：
  - `health.demo_mode === true` 时显示琥珀色胶囊「● 演示模式」（底 `--amber-soft`、字 `--amber-ink`、边框 `--amber-line`，左侧 6px 圆点 `--amber`），`title` 提示「当前无可用真实转写引擎，auto 将使用离线演示引擎（生成演示数据）」。点击跳转 `#/settings`。
  - 引擎摘要胶囊：「引擎：演示」/「引擎：本地 Whisper」/「引擎：云端 ASR」，中性样式（底 `--surface-2`、边框 `--line`、字 `--ink-2`），点击跳转 `#/settings`。
  - 健康检查失败时右侧显示红色胶囊「服务不可用」。
- **Toast 容器**：固定在右上角（AppBar 下方 16px，右侧 24px），宽度 320–380px，堆叠间隔 8px，层级高于模态框。
- **模态框容器**：全屏遮罩 `rgba(23,36,45,.45)`，内容居中。
- **脚本与资源**：`web/index.html` 通过 `<link rel="stylesheet" href="/static/css/app.css">`、`<script type="module" src="/static/js/app.js">` 引入；favicon 用内联 `data:image/svg+xml` 的 `<link rel="icon">`，避免额外请求 404。

### 3.1 工作台 `#/workbench` 与 `#/workbench/{jobId}`

#### 3.1.1 布局（桌面优先，参考视口 1440×900）

```
┌ 页面标题行 ──────────────────────────────────────────────────────────────────────┐
│ 工作台（24px/600）                                          右侧：引擎与设置快捷提示  │
│ 上传通话录音，自动完成转写、说话人区分与摘要                                          │
├───────────────────────────────┬──────────────────────────────────────────────────┤
│ 左列 380px（队列）              │ 右列 minmax(0,1fr)（任务详情）                       │
│ ┌ 上传卡片 ─────────────────┐  │ ┌ 详情卡（选中任务时）或空态 ─────────────────────┐  │
│ │ 虚线上传区（拖拽/点击）      │  │ │                                                  │  │
│ │ 支持格式 + 大小上限提示      │  │ │                                                  │  │
│ └───────────────────────────┘  │ │                                                  │  │
│ ┌ 任务队列 (N)   [刷新] ─────┐  │ │                                                  │  │
│ │ [队列项 1] 选中高亮          │  │ │                                                  │  │
│ │ [队列项 2]                  │  │ │                                                  │  │
│ │ ...                         │  │ └──────────────────────────────────────────────────┘  │
│ └───────────────────────────┘  │                                                  │
└───────────────────────────────┴──────────────────────────────────────────────────┘
```

- 栅格：`display:grid; grid-template-columns: 380px minmax(0,1fr); gap: 24px; align-items:start;`
- 视口 < 1180px：左列 340px；视口 < 980px：单列（队列在上、详情在下）。所有卡片 `min-width: 0`，长文件名/长文本必须 `overflow-wrap:anywhere` 或省略号截断，禁止横向溢出。
- 两列均为独立卡片，页面整体不出现横向滚动条（1440×900 与 1280×800 下必须成立）。

#### 3.1.2 上传卡片（Dropzone）

- 结构：`<div class="dropzone" role="button" tabindex="0" aria-label="上传录音文件">`，内含：上传图标（40px，`--brand`，圆形浅底 `--brand-soft`）、主文案「拖拽录音文件到这里，或点击选择」（15px/600 `--ink`）、副文案「支持 wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等格式，可一次选择多个文件」（12.5px `--ink-3`）、限制说明「单个文件不超过 {max_upload_mb} MB」（12px `--ink-4`，数值来自 health 的 `queue.max_upload_mb`）。
- 隐藏 `<input type="file" multiple accept=".wav,.mp3,.m4a,.amr,.aac,.flac,.ogg,.opus,.wma,.mp4,.webm,audio/*">`；点击 dropzone 或键盘 Enter/Space 触发选择。
- 拖拽悬停（`dragover`）：边框变 `--brand` 实线、底色 `--brand-soft`、主文案变「松开即可上传」。拖离/放下恢复。必须阻止浏览器默认的「打开文件」行为（`dragover`/`drop` 均 `preventDefault`）。
- 选择文件后的**客户端预校验**（不通过则直接生成本地失败项，不发起请求，文案如下）：
  - 扩展名不在允许列表 → 「不支持的文件类型：{ext}，请上传 wav/mp3/m4a/amr/aac/flac/ogg/opus/wma 等音频文件」
  - 大小为 0 → 「文件为空，无法上传」
  - 大小超过上限 → 「文件超过 {max_upload_mb} MB 上限」
  - 允许扩展名（小写，含点）：`.wav .mp3 .m4a .amr .aac .flac .ogg .opus .wma .mp4 .webm`
- **上传并发**：最多 2 个并发 `POST /api/jobs`（每个文件一个请求，multipart 字段名 `file`）；队列顺序按用户选择顺序。
- 上传中队列项：显示文件名、大小、状态「上传中…」、细进度条（可用 `XMLHttpRequest.upload.onprogress`；若用 `fetch` 无法获取进度则显示不定进度条，两种均可）。
- 上传成功后：用 202 返回的 job 替换本地临时项，进入服务端状态轮询；若当前 URL 为 `#/workbench` 且这是本批第一个成功的任务 → `location.hash = '#/workbench/{jobId}'`。
- 上传失败（4xx：解析统一错误体 `error.message`；网络错误：「上传失败，请检查服务是否运行」）：队列项变为本地失败态（红色左边条，展示原因 + 「移除」按钮）。

#### 3.1.3 任务队列卡片（左列）

- 卡片头部：标题「任务队列」（15px/600）+ 数量徽章「{N}」（显示最近 20 条总数）+ 右侧图标按钮「刷新」（点击重新拉取列表）。
- 队列项为 `<a href="#/workbench/{jobId}">` 卡片（整项可点）：
  - 第一行：文件类型图标（16px，`--ink-3`） + 标题（14px/600，单行省略，`title` 属性放完整标题）+ 右侧状态徽章 `queued`「排队中」/`processing`「处理中」/`completed`「已完成」/`failed`「失败」；`is_demo` 为真时在状态徽章左侧加琥珀色小徽章「演示」（仅当 `engine_used === "demo"`）。
  - 第二行元信息（12px `--ink-3`，用「 · 」分隔）：时长（未知显示 `--:--`）、声道（`2 声道` / `1 声道` 或未知时省略）、文件大小、创建时间（`MM-DD HH:mm`）。
  - 第三行（仅 `queued`/`processing` 时显示）：进度条 + 右侧百分比 + 下方 `stage_message`（12px `--ink-3`）。`queued` 时进度条 0% 并用斜纹/浅色轨道表达等待。
  - 第三行（`completed` 时）：不显示进度条；显示单一灰字「{segment_count} 段 · 摘要：{规则摘要|AI 摘要}」；`failed` 时显示红色小字 `error_message`（单行省略）。
  - 选中态（当前 `jobId` 等于该项）：边框 `--brand`，`box-shadow: 0 0 0 3px var(--brand-soft)`，左侧 3px `--brand` 竖条。
- 队列为空：「还没有任务」+ 说明「上传录音后，任务会在这里显示实时进度。」
- 队列加载失败：内联错误条「队列加载失败」+「重试」。
- 队列加载中：3 个骨架项（高 84px）。
- 队列只显示最近 20 条（`page=1&page_size=20`，按创建时间倒序）；更多记录引导到历史记录页（队列底部文字链接「查看全部历史记录 →」）。

#### 3.1.4 详情区（`#/workbench/{jobId}`）

按 `status` 分四种渲染，公共头部一致：

**公共头部（详情卡顶部）**
- 第一行：标题（18px/600，单行省略，`title` 提示全文）；右侧操作区：
  - 导出下拉按钮「导出 ▾」（仅 `completed` 可用；否则禁用并 `title="任务完成后可导出"`）。菜单项见 §3.1.5。
  - 「重试」按钮（仅 `failed` 时显示，主按钮样式，带刷新图标）。
  - 「删除」图标+文字按钮（幽灵危险样式）。
- 第二行元信息（12.5px `--ink-3`，用「 · 」分隔，过长自动换行）：`original_filename`、文件大小、时长、`{channels} 声道（双声道/单声道）`、转写完成时间 `YYYY-MM-DD HH:mm`（未完成显示创建时间）。
- 第三行：引擎徽章行：`engine_used` 为 `demo` → 琥珀徽章「演示引擎」+ 琥珀徽章「演示」；`local` → 青色徽章「本地 faster-whisper」；`cloud` → 靛蓝徽章「云端 ASR」；未开始处理时显示 `engine_requested` 的中文名 + 「待解析」。

**A. 已完成 `completed`**（截图验收主场景，必须在 1440×900 一屏内看到：标题、演示提示条、摘要卡、说话人条与至少前 3 条转写分段）

1. **演示提示条（仅 `is_demo === true`）**：整宽横幅，底 `--amber-soft`、边框 1px `--amber-line`、圆角 8px、padding 10px 14px、左侧警告三角图标 `--amber`、文字「演示引擎生成内容，非真实语音识别结果」（13.5px/600，`--amber-ink`）。**必须出现在摘要卡之前**。
2. **摘要卡片**（`--surface-2` 底，圆角 12px，padding 16px 18px）：
   - 标题行：左「摘要」（15px/600）；右来源标签：
     - `summary.source === "llm"` → 品牌浅底徽章「AI 摘要」；
     - `summary.source === "rule"` 且无 `fallback_reason` → 中性徽章「规则摘要」；
     - `summary.source === "rule"` 且有 `fallback_reason` → 琥珀徽章「规则摘要 · AI 不可用已回退」，并在其下方 12px 灰字显示 `fallback_reason`。
   - 摘要段落（15px/1.75，`--ink`）。
   - 「关键要点」小标题（13px/600 `--ink-2`）+ 无序列表（圆点 `--brand`，14px/1.65）。空数组时显示「暂无要点」。
   - 「待办事项」小标题 + 列表（每项前置 16px 空心方框图标，非交互）。空数组时显示「未识别到明确待办事项」。
   - 「关键词」小标题 + 行内 chips（底 `--surface`、边框 `--line`、圆角 999px、12px、padding 2px 10px、`--ink-2`）。
3. **说话人条**：小标题「说话人」（13px/600 `--ink-2`）+ 一排说话人 chips（按 `speakers` 顺序）：
   - chip 结构：`● 名字  {segment_count} 段  ✎`；圆点 8px 为说话人主色；名字 14px/600；段数 12px `--ink-3`；✎ 为图标按钮（`aria-label="重命名说话人 {name}"`）。
   - 点击 ✎ → chip 原地变为编辑态：输入框（宽 132px，高 32px，预填当前名字，自动聚焦并全选）+ 确认图标按钮（✓）+ 取消图标按钮（✕）。Enter 保存、Esc 取消、失焦不自动保存。
   - 校验：`trim()` 后 1–20 个字符，不允许换行/控制字符；不合法时输入框红色边框 + 下方 12px 红字「名字需为 1–20 个字符」。
   - 保存：`PATCH /api/jobs/{id}/speakers`，body `{"speakers":[{"speaker_id":"spk0","name":"新名字"}]}`。成功 → 用响应更新 `speakers`，并把当前 `segments` 中同 `speaker_id` 的 `speaker_name` 同步替换（无需重拉详情）；Toast「已更新说话人名称」。失败 → Toast 显示 `error.message`，保持编辑态。
   - 展示规则：分段区、导出文件一律显示**当前 `name`**；`speaker_name === default_name` 时即默认名「坐席 / 客户 / 说话人 1」。
4. **转写全文**：
   - 标题行：「转写全文」（13px/600 `--ink-2`）+ 右侧灰字「共 {segment_count} 段 · {char_count} 字」。
   - 分段列表容器（底 `--surface`，边框 1px `--line`，圆角 12px，内部 padding 4px 18px）：
     - 每个 segment 一行：`grid-template-columns: 64px 1fr; gap: 12px; padding: 10px 0;` 行间 1px 分隔线 `--line`（最后一行无）。
     - 左列：时间戳 `mm:ss`（≥1 小时用 `h:mm:ss`，12px mono，`--ink-3`，`padding-top:3px`，`title` 显示完整区间 `00:01:12 – 00:01:16`）。
     - 右列第一行：说话人标签 = 8px 圆点（主色）+ 名字（13.5px/600，颜色 `--ink`）+ `role` 小徽章（「坐席」/「客户」/「说话人」仅在默认名时显示？——**固定显示**：role=`agent`→「坐席」，`customer`→「客户」，`speaker`→「说话人」，12px，底为对应说话人浅底色，字为主色；名字被改为非默认名时 role 小徽章仍显示，用于说明身份）。
     - 右列第二行：转写文本（15px/1.75，`--ink`，`white-space: pre-wrap; overflow-wrap: anywhere`）。
     - 整行左侧不加色条，避免与队列选中态混淆；用圆点+徽章表达说话人颜色即可。
   - 分段为空（极端情况）：「未识别到语音内容」。
   - 长列表（>200 段可选虚拟滚动；MVP 直接全量渲染即可）。
5. **导出**：见 §3.1.5。

**B. 处理中 `processing`**
- 顶部进度卡：大字进度 `{progress}%`（32px/700 `--brand`，mono）+ 进度条（高 8px）+ `stage_message`（14px `--ink-2`）。
- 5 步阶段指示器（横向）：解析音频 → 转码预处理 → 语音转写 → 合并分段 → 生成摘要。已完成步骤用 ✓ 图标 `--brand`，当前步骤用旋转 spinner + `--brand` 文字 600，未开始步骤 `--ink-4`。映射：`probing`=第 1 步，`extracting`=第 2 步，`transcribing`=第 3 步，`merging`=第 4 步，`summarizing`=第 5 步。
- 下方骨架：摘要骨架（3 行灰条）+ 分段骨架（3 行）。
- 若已进入 `summarizing` 且 `engine_used === "demo"`，仍显示演示提示条。

**C. 排队中 `queued`**
- 居中信息块：时钟图标 + 「排队等待中」（15px/600）+ 灰字「前面的任务完成后将自动开始，您可以留在本页等待结果。」+ 进度 0%。

**D. 失败 `failed`**
- 危险提示卡（底 `--danger-soft`、边框 `--danger-line`、圆角 12px、padding 16px 18px）：标题「转写失败」（15px/600，`--danger`）+ `error_message`（14px，`--ink`）+ 灰字「错误码：`{error_code}`」+ 主按钮「重试」（点击 `POST /api/jobs/{id}/retry`，成功后回到处理中/排队中视图）+ 次按钮「删除」。
- 若失败发生在转写阶段且 `engine_requested === "local"` 等引擎类错误，在错误消息下方给出「前往设置查看引擎状态 →」链接（`#/settings`）。

**E. 详情区其他状态**
- `#/workbench`（未选任务）空态：居中插画式图形（64px 圆底 `--brand-soft` + 40px 波形图标 `--brand`）+ 标题「选择或上传一段录音开始」（16px/600）+ 说明「左侧上传录音后，这里会展示转写全文、摘要与导出操作。」（13.5px `--ink-3`，max-width 360px 居中）。
- 加载中：详情骨架（头部 2 条灰条 + 摘要卡骨架 + 3 行分段骨架）。
- 404：图标（40px `--ink-4`）+ 标题「任务不存在或已被删除」+ 按钮「返回工作台」（跳 `#/workbench`）+ 文字链接「查看历史记录」。
- 其他请求错误（5xx/网络）：「加载失败：{message}」+ 「重试」按钮。
- 详情卡底部不需要额外操作栏。

#### 3.1.5 导出下拉菜单

- 触发：点击「导出 ▾」展开菜单（绝对定位在按钮下方右对齐，宽 236px，白底，圆角 10px，边框 `--line`，阴影 `--shadow-md`，padding 6px）；点击外部或 Esc 关闭；`aria-expanded`/`aria-haspopup="menu"`。
- 菜单项（每项为 `<a href="/api/jobs/{id}/export?format={fmt}" download>`，高 36px，含文件类型图标 + 主文字 + 右侧扩展名灰字）：
  1. 「TXT 纯文本」`.txt` → `format=txt`
  2. 「SRT 字幕」`.srt` → `format=srt`
  3. 「Markdown 纪要」`.md` → `format=md`
  4. 「Word 文档」`.docx` → `format=docx`
  5. 「JSON 数据」`.json` → `format=json`
- 非 `completed` 状态不渲染菜单（按钮禁用）。
- 菜单打开时（若 `is_demo`）顶部显示一行 12px 琥珀提示「导出文件将包含演示数据标注」。

### 3.2 历史记录 `#/history`

```
┌ 页面标题行：历史记录（24px/600）                [刷新] ─────────────────────────────┐
│ 副标题：查看全部转写任务，支持关键词搜索与状态筛选                                        │
├ 统计卡区（4 列等宽，gap 16px）─────────────────────────────────────────────────────┤
│ [全部任务 12]   [已完成 9]   [失败 2]   [累计时长 1 小时 30 分]                          │
├ 工具栏（卡片内）───────────────────────────────────────────────────────────────────┤
│ [🔍 搜索标题、文件名或转写文本…            ]   [全部|排队中|处理中|已完成|失败]           │
├ 表格 ─────────────────────────────────────────────────────────────────────────────┤
│ 标题 / 文件名 | 状态 | 引擎 | 时长 | 说话人 | 创建时间 | 操作                            │
│ ... 每页 10 行 ...                                                                   │
├ 分页：共 12 条 · 第 1 / 2 页            [上一页] [下一页] ─────────────────────────────┤
└───────────────────────────────────────────────────────────────────────────────────┘
```

- **统计卡**（数据来自 `GET /api/stats`，与列表并行请求）：
  - 4 张卡：`全部任务`（`total_jobs`，副行灰字「其中演示任务 {demo_jobs} 条」）、`已完成`（`completed_jobs`，数字 `--success`）、`失败`（`failed_jobs`，数字 `--danger`，为 0 时用 `--ink`）、`累计录音时长`（`total_duration_ms` 格式化为「X 小时 Y 分 / X 分 Y 秒 / Y 秒」，数字 24px/700，无需副行）。
  - 卡片：白底、边框 `--line`、圆角 12px、padding 16px 18px；标签 12.5px `--ink-3`，数字 26px/700 `--ink`（等宽数字 `font-variant-numeric: tabular-nums`）。
  - 统计加载失败：4 张卡显示占位「--」，不阻塞列表。
- **工具栏**：
  - 搜索框：高度 36px，左侧搜索图标，placeholder「搜索标题、文件名或转写文本…」，`maxlength=100`；输入防抖 300ms 后以 `q` 重新查询并重置 `page=1`；输入框右侧有清除按钮（有内容时出现）。提交时会 `trim()`，空串等于不传 `q`。
  - 状态筛选：分段控件（胶囊组，5 项：全部 / 排队中 / 处理中 / 已完成 / 失败，分别对应不传 `status`、`queued`、`processing`、`completed`、`failed`），切换后重置 `page=1` 立即查询。
- **表格**：
  - 表头（12.5px/600 `--ink-3`，底 `--surface-2`，高 40px，圆角顶部 10px）：`标题`（自适应，最宽）、`状态`（96px）、`引擎`（96px）、`时长`（88px，右对齐）、`说话人`（76px，右对齐）、`创建时间`（140px）、`操作`（168px，右对齐）。
  - 数据行高 ≥ 56px，hover 底 `--surface-2`，行间 1px `--line`。点击标题或「查看」→ `location.hash = '#/workbench/{id}'`；点击行其他空白处不强制跳转（避免与按钮冲突），行本身不做整行点击。
  - `标题` 单元格：主行标题（14px/600 `--ink`，单行省略）+ 副行 `original_filename`（12px `--ink-3`，单行省略）。
  - `状态`：状态徽章（同队列：排队中/处理中/已完成/失败）。
  - `引擎`：`demo` → 琥珀徽章「演示」；`local` → 青徽章「本地」；`cloud` → 靛蓝徽章「云端」；`null` → 「—」。
  - `时长`：`mm:ss` 或 `h:mm:ss`，等宽数字；未知「--:--」。
  - `说话人`：`speakers` 数量（`speaker_count`，数字）；无则「—」。
  - `创建时间`：`YYYY-MM-DD HH:mm`（本地时区）。
  - `操作`：文字按钮「查看」；`failed` 时追加「重试」；追加危险文字按钮「删除」。均为 13px 文字按钮，间距 12px。
- **分页**：`page_size` 固定 10；底部左侧灰字「共 {total} 条 · 第 {page} / {pages} 页」（`total=0` 时隐藏分页条）；右侧「上一页」「下一页」按钮（disabled 边界）。页码变化后滚动到列表顶部。
- **状态与空态**：
  - 首次加载：表体 5 行骨架行。
  - 完全无记录（`total===0` 且无 `q` 且无 `status`）：卡片内空态，大号图标（时钟/文件 40px）+ 标题「还没有转写记录」+ 说明「上传第一段通话录音，几分钟内即可得到可检索的转写稿与摘要。」+ 主按钮「去上传录音」（`#/workbench`）。
  - 搜索/筛选无结果：标题「没有找到匹配的记录」+ 说明「试试更换关键词，或清除筛选条件后重试。」+ 次按钮「清除筛选条件」（清空 `q` 与 `status` 并重查）。
  - 列表请求失败：内联错误条「加载失败：{message}」+「重试」按钮；保留旧数据不清空。
- **删除**：点击「删除」弹出确认模态（规范见 §3.4 模态框），确认后 `DELETE /api/jobs/{id}`；成功 → Toast「已删除」并重新加载统计与当前页（若当前页删空且 `page>1` 则回到上一页）；失败（如 409 JOB_BUSY）→ Toast 显示 `error.message`。
- **重试**：`POST /api/jobs/{id}/retry`；成功 → Toast「已重新加入队列」，立即刷新列表与统计，并进入轮询。

### 3.3 设置 `#/settings`

内容区 max-width 960px。结构：页面标题行 → 引擎状态区 → 表单卡片 ×4 → 底部保存。

```
┌ 页面标题行：设置（24px/600） 副标题：配置转写引擎、摘要服务与上传限制                      ┐
│                                              [恢复默认]  [保存设置]                        │
├ 引擎状态（3 张并排小卡）────────────────────────────────────────────────────────────┤
│ [本地 faster-whisper  不可用]   [云端 ASR  未配置]   [演示引擎  始终可用]                  │
│  未安装 faster-whisper         尚未填写 Base URL 与 Key    离线可用 · 生成演示数据          │
│  $ pip install -r requirements-asr.txt   （启用指引，仅不可用时显示）                      │
├ ① 转写引擎 ─────────────────────────────────────────────────────────────────────────┤
│ 默认引擎   (● 自动（推荐）) ( 本地 faster-whisper ) ( 云端 ASR ) ( 演示引擎 )               │
│            说明：自动 = 本地可用则用本地 → 否则云端已配置则用云端 → 否则演示引擎              │
│ 识别语言   [自动检测 ▾]                                                                   │
│ 本地模型   [small ▾]   说明：仅本地引擎使用；模型需提前下载到 data/models/<名称>/             │
├ ② 云端 ASR（OpenAI 兼容）───────────────────────────────────────────────────────────┤
│ Base URL   [https://api.example.com/v1                          ]                        │
│ API Key    [••••••••••••••••            ] 已保存：sk-****abcd  [清除]                     │
│ 模型       [whisper-1                                           ]                        │
├ ③ AI 摘要（OpenAI 兼容 /chat/completions）──────────────────────────────────────────┤
│ [✓] 启用 AI 摘要（关闭时使用规则摘要）                                                     │
│ Base URL / API Key / 模型（同 ② 样式）                                                     │
├ ④ 上传与处理 ────────────────────────────────────────────────────────────────────────┤
│ 单文件大小上限  [ 200 ] MB   （1–1024）                                                    │
└─────────────────────────────────────────────────────────────────────────────────────┘
```

- **页面标题行**：右侧按钮「恢复默认」（次按钮，把表单重置为内置默认值，仅重置表单不自动保存，并 Toast「已恢复为默认值，点击保存后生效」）与「保存设置」（主按钮；提交中显示 spinner + 「保存中…」并禁用；**无改动时禁用**；提交时**仅提交发生变化的字段**，`api_key` 仅在用户输入新值或点击「清除」时携带）。
- **引擎状态区**（数据来自 `GET /api/settings` 的 `engine_status`，结构与 `health.engines` 相同；三张卡片等宽，gap 16px）：
  - 卡片：底 `--surface`，边框 `--line`，圆角 12px，padding 14px 16px。第一行：引擎名（14px/600）+ 右侧状态徽章：`available===true` → 绿色「可用」；否则红色「不可用」（云端未配置时显示中性「未配置」）。
  - 第二行：`message`（13px `--ink-2`）。
  - 第三行（仅 `available===false` 且有 `hint`）：等宽小字启用指引，底 `--surface-2`，圆角 6px，padding 8px 10px，12px mono，可换行（`overflow-wrap:anywhere`）。
  - 三张卡固定顺序：`本地 faster-whisper`、`云端 ASR`、`演示引擎`。演示引擎卡片副说明「离线可用，生成演示数据，非真实语音识别结果」。
- **表单控件规范**：
  - 每行 `display:grid; grid-template-columns: 180px minmax(0,1fr); gap: 16px;` 左侧 label（13.5px/500 `--ink-2`，padding-top 9px）+ 右侧控件列（控件 + 12.5px `--ink-3` 说明文字）。行间距 16px。
  - 单选组（默认引擎）：纵向排列 4 个选项，每项为原生 `<input type="radio">`（accent-color `--brand`）+ 名称（14px）+ 一行说明（12.5px `--ink-3`）：
    - 自动（推荐）：「本地可用用本地 → 云端已配置用云端 → 否则使用演示引擎」
    - 本地 faster-whisper：「离线转写，需安装 faster-whisper 并准备模型」
    - 云端 ASR：「调用 OpenAI 兼容 /audio/transcriptions，需在下方填写配置」
    - 演示引擎：「不进行真实语音识别，生成固定的演示数据，用于离线体验与测试」
  - 下拉框：原生 `<select>`，高 36px，圆角 8px，右侧自绘箭头（背景内联 SVG data URI 或包裹层 + 内联 SVG 图标，禁止外链）。
    - 识别语言选项：`auto` 自动检测、`zh` 中文、`en` 英语、`ja` 日语、`ko` 韩语、`yue` 粤语。
    - 本地模型选项：`tiny`（最快，精度低）、`base`（较快）、`small`（推荐，均衡）、`medium`（较慢，精度高）、`large-v3`（最慢，精度最高）——选项文本可带说明，提交值为模型名。
  - 输入框：高 36px，圆角 8px，边框 `--line-strong`，`padding: 0 12px`；占位符 `--ink-4`。URL 输入 `type="url"` + `inputmode="url"`，placeholder `https://api.example.com/v1`。
  - API Key 输入：`type="password"`，`autocomplete="new-password"`，`spellcheck="false"`。placeholder 规则：
    - 已配置（`api_key_set === true`）：`已保存：{api_key_masked}，留空则保持不变`
    - 未配置：`请输入 API Key`
    - 输入框下方状态行（12.5px `--ink-3`）：已配置时「当前：已配置（{api_key_masked}）」+ 文字按钮「清除」；点击「清除」→ 清空输入框、标记该 key 待清除（状态行变为琥珀色「保存后将清除已保存的 Key」并出现「撤销」按钮）。
    - 提交语义（与 API 一致）：用户未输入且未点清除 → 不提交 `api_key` 字段；用户输入了非空值 → 提交该值；点了清除 → 提交 `""`。
  - 「启用 AI 摘要」复选框：原生 `<input type="checkbox">`（accent-color `--brand`，18px）+ 标签「启用 AI 摘要」+ 说明「关闭时始终使用规则摘要；开启后若调用失败会自动回退规则摘要」。
  - 大小上限：`<input type="number" min="1" max="1024" step="1">` 宽 120px + 右侧单位「MB」+ 说明「超过上限的文件将被拒绝上传（HTTP 413）」。
- **客户端校验**（保存前，逐项，不合法则输入框红框 + 下方红字并把焦点移到第一个错误项）：
  - Base URL：允许为空；非空必须以 `http://` 或 `https://` 开头，否则「请输入以 http:// 或 https:// 开头的地址」。
  - 模型名：云端 ASR 模型与 AI 摘要模型均必填（1–100 字符），否则「请填写模型名称」。
  - `max_upload_mb`：1–1024 的整数，否则「请输入 1–1024 之间的整数」。
  - 服务端校验失败（422）→ 顶部内联错误条 + Toast「保存失败：{error.message}」，保留用户输入。
- **保存成功**：Toast「设置已保存」，用响应刷新本地 `settings` 状态与引擎状态区；`default_engine` 等修改对**之后开始处理**的任务生效，已在排队/处理中的任务不受影响（下一步骤读取设置的情况除外：摘要阶段总是读取最新 LLM 设置）。
- **离开确认**：表单存在未保存修改时切换路由 → `confirm('设置有未保存的修改，确定离开吗？')`（或自绘模态），取消则留在原页。
- **加载态**：进入页面先显示骨架（3 张卡 + 表单骨架）；加载失败：整页内联错误条 + 「重试」。
- 表单 dirty 判断基于与最后一次加载/保存的快照逐字段比较。
- 设置页不提供「测试连接」按钮（非目标；联网行为保持最小）。

### 3.4 通用组件规范（两页以上复用）

| 组件 | 规范 |
|---|---|
| 状态徽章 | 高 22px，padding 0 8px，圆角 999px，12px/500，左侧 6px 圆点或 12px 图标；`queued`：底 `#EDF0F2` 字 `#3F4E5A` 点 `#7A8894`；`processing`：底 `--brand-soft` 字 `--brand-ink` 点 `--brand`（圆点带 1.2s 呼吸动画）；`completed`：底 `--success-soft` 字 `--success` 点 `--success`；`failed`：底 `--danger-soft` 字 `--danger` 点 `--danger` |
| 演示徽章 | 高 22px，底 `--amber-soft`，字 `--amber-ink`，边框 1px `--amber-line`，文字「演示」（可带 12px 感叹号图标） |
| 进度条 | 轨道高 6px（详情大号 8px），圆角 999px，轨道色 `#E9E5DC`，填充 `--brand`（`is_demo` 任务填充 `--amber`），宽度过渡 180ms；`role="progressbar"` + `aria-valuenow` |
| 主按钮 | 高 36px，padding 0 16px，圆角 8px，底 `--brand`，字白，14px/600；hover `--brand-hover`；active `--brand-active`；disabled 透明度 .45；loading：16px spinner + 文案保持 |
| 次按钮 | 同上尺寸，白底，边框 1px `--line-strong`，字 `--ink-2`；hover 底 `--surface-2` 边框 `--ink-4` |
| 幽灵/文字按钮 | 无底无框，字 `--ink-2`，hover 底 `--surface-3`；危险文字按钮字 `--danger`，hover 底 `--danger-soft` |
| 图标按钮 | 32×32px，圆角 8px，图标 16–18px，hover 底 `--surface-3`；必须有 `aria-label` 与 `title` |
| 输入框/下拉 | 高 36px，圆角 8px，边框 1px `--line-strong`，底 `#FFF`；hover 边框 `--ink-4`；focus 边框 `--brand` + 外圈 `0 0 0 3px rgba(27,94,99,.28)`；error 边框 `--danger` + 外圈 `0 0 0 3px rgba(179,54,47,.20)`；disabled 底 `--surface-2` 字 `--ink-4` |
| 卡片 | 白底，边框 1px `--line`，圆角 12px，`--shadow-sm`，padding 20px（队列/详情卡 20px，内部子卡 16px） |
| Toast | 右上角，底 `#17242D`，字 `#FFF`，圆角 10px，padding 12px 14px，`--shadow-lg`，左侧 16px 状态图标（成功 ✓ `#5FD3A0` / 失败 ⚠ `#FF8A80` / 信息无图标），14px，自动消失 3500ms，可叠加最多 3 条，`role="status"` |
| 模态框 | 宽 400px（`max-width: calc(100vw - 48px)`），白底，圆角 16px，`--shadow-lg`，padding 24px；标题 16px/600，正文 14px `--ink-2`，底部按钮右对齐（次按钮「取消」+ 主/危险按钮）。遮罩点击与 Esc 关闭；打开时焦点进入模态框，关闭后还原 |
| 骨架屏 | 底 `--surface-3`，圆角 6px，1.4s 线性渐变扫光动画；`prefers-reduced-motion: reduce` 时静止 |
| 空态 | 图标置于 72px 圆形浅底（`--surface-3`）中，图标 36px `--ink-4`（或 `--brand`）；标题 15px/600 `--ink-2`；说明 13px `--ink-3` 居中 max-width 360px；可选一个主按钮 |
| 内联错误条 | 底 `--danger-soft`，边框 1px `--danger-line`，圆角 8px，padding 10px 12px，13.5px 字 `--danger`，左侧警告图标，右侧「重试」文字按钮 |

---

## 4. 视觉规范

### 4.1 设计方向

**「暖纸墨青」**：暖灰纸感页面底（`#F3F1EC`）+ 纯白卡片，主色为低饱和深青（petrol teal，专业、沉稳、长时间阅读不刺眼），琥珀色专用于「演示数据 / 需注意」语义。整体气质是「桌面工具 + 编辑部文档感」：信息密度适中、分隔线纤细、数字使用等宽字体、没有大面积渐变与装饰性插画，所有图形（logo、空态图标、状态图标、下拉箭头）一律内联 SVG。

### 4.2 色板（CSS 自定义属性，定义在 `:root`）

```css
:root {
  /* 中性 */
  --bg: #F3F1EC;            /* 页面背景（暖纸灰） */
  --surface: #FFFFFF;       /* 卡片/输入框 */
  --surface-2: #FAF9F6;     /* 次级面板、表头、摘要卡底 */
  --surface-3: #EFECE5;     /* hover 行、骨架、空态圆底 */
  --ink: #17242D;           /* 主文字 */
  --ink-2: #46545E;         /* 次文字 */
  --ink-3: #64717B;         /* 辅助文字（白底对比度 ≥ 4.5:1） */
  --ink-4: #959FA7;         /* 占位符、禁用文字（不用于正文） */
  --line: #E3DFD6;          /* 分割线、卡片描边 */
  --line-strong: #CFC9BD;   /* 输入框描边、次按钮描边 */

  /* 品牌（深青） */
  --brand: #1B5E63;
  --brand-hover: #154A4E;
  --brand-active: #0F3A3D;
  --brand-soft: #E2F0F0;    /* 激活导航底、浅底徽章 */
  --brand-soft-2: #CDE4E5;  /* 选中描边外圈 */
  --brand-ink: #0E3B3F;     /* 浅底上的文字 */

  /* 琥珀（演示 / 提醒） */
  --amber: #B8651B;
  --amber-soft: #FCEFE0;
  --amber-line: #EBC9A2;
  --amber-ink: #7A410D;

  /* 语义 */
  --success: #237A52;  --success-soft: #E1F2E8;  --success-line: #B7DEC8;
  --warning: #A16207;  --warning-soft: #FBF3DC;  --warning-line: #EDD9A3;
  --danger:  #B3362F;  --danger-soft:  #FBE9E7;  --danger-line:  #EFC2BE;

  /* 阴影 */
  --shadow-sm: 0 1px 2px rgba(23,36,45,.06);
  --shadow-md: 0 1px 2px rgba(23,36,45,.05), 0 6px 16px rgba(23,36,45,.08);
  --shadow-lg: 0 24px 48px rgba(23,36,45,.18);
  --focus-ring: 0 0 0 3px rgba(27,94,99,.28);
  --focus-ring-danger: 0 0 0 3px rgba(179,54,47,.20);
}
```

- 页面背景 `--bg`；卡片 `--surface`；不要在 `--bg` 上直接放正文（正文一律在 `--surface`/`--surface-2` 上）。
- 强调色只使用 `--brand`；琥珀色只用于演示/回退/提醒语义，不用于普通主按钮。
- 危险操作仅「删除」「失败态」使用 `--danger`。
- 禁止使用纯黑 `#000`、纯白以外的外部色，禁止渐变背景大色块（进度条与骨架的线性扫光除外）。

### 4.3 字体与字阶

```css
--font-sans: "Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC",
             "Hiragino Sans GB", "Noto Sans SC", system-ui, sans-serif;
--font-mono: "Cascadia Mono", "Consolas", "SFMono-Regular", ui-monospace, Menlo, monospace;
```

- 全局 `font-family: var(--font-sans)`；时间戳、进度百分比大字、统计数字、错误码、启用指引命令用 `--font-mono`；数字容器加 `font-variant-numeric: tabular-nums`。
- **禁止** `@font-face` 外链、Google Fonts、任何 CDN 字体；只允许系统字体栈。

| Token | 字号/行高 | 字重 | 用途 |
|---|---|---|---|
| `--text-display` | 24px / 1.3 | 600 | 页面主标题（工作台/历史记录/设置） |
| `--text-stat` | 26px / 1.2 | 700 | 统计卡数字、详情进度百分比（32px/700） |
| `--text-h2` | 18px / 1.4 | 600 | 详情标题、区块大标题 |
| `--text-h3` | 15px / 1.45 | 600 | 卡片标题（摘要正文同样 15px，行高见 `--text-transcript`） |
| `--text-body` | 14px / 1.6 | 400 | 正文、表单、表格主行 |
| `--text-transcript` | 15px / 1.75 | 400 | 转写正文、摘要段落 |
| `--text-sm` | 13px / 1.55 | 400 | 辅助说明、元信息、按钮文字（按钮 14px） |
| `--text-xs` | 12px / 1.45 | 500 | 徽章、标签、时间戳（mono 12px）、表头 |

### 4.4 间距、圆角、阴影、动效

- 间距刻度（px）：`4, 8, 12, 16, 20, 24, 32, 40, 48`。页面左右 padding 32px，卡片 padding 20px，卡片内区块间距 16–20px，表单行距 16px，工具栏与表格间距 12px。
- 圆角：`4`（小徽章内元素）、`6`（骨架/提示块）、`8`（按钮/输入框/导航项）、`10`（菜单/表格容器）、`12`（卡片）、`16`（模态框）、`999`（胶囊/进度条）。
- 阴影：默认卡片 `--shadow-sm`；悬停上浮不用于卡片（避免抖动）；下拉菜单 `--shadow-md`；模态框与 Toast `--shadow-lg`。
- 动效：hover 颜色过渡 120ms ease-out；进度条宽度 180ms ease-out；spinner `0.9s linear infinite`；processing 圆点呼吸 `1.2s ease-in-out infinite`。`@media (prefers-reduced-motion: reduce)` 下关闭所有非必要动画（进度条宽度与 spinner 可保留 spinner 但去掉呼吸/扫光）。
- 焦点可见：所有可交互元素 `:focus-visible { outline: none; box-shadow: var(--focus-ring); border-color: var(--brand); }`；不得用 `outline: none` 清除焦点而不给替代样式。
- 滚动条：默认系统滚动条即可，不自定义隐藏。

### 4.5 说话人配色（固定映射）

| `role` | 主色（圆点/文字/导出无需颜色） | 浅底（role 徽章底） | 深字（浅底上的文字） |
|---|---|---|---|
| `agent`（坐席，spk0） | `#1B5E63` | `#E2F0F0` | `#0E3B3F` |
| `customer`（客户，spk1） | `#A34E1C` | `#FBEADD` | `#6E3411` |
| `speaker`（单声道说话人，spk0） | `#3F4C9E` | `#E9EBF8` | `#2A3470` |
| 其他/扩展说话人（spk2、spk3…） | 依次循环 `#237A52`、`#7A4A8C`、`#8A6D0B`、`#2B6CA3` | 对应 `#E1F2E8`、`#F1E7F5`、`#F7EFD6`、`#E4EFF8` | `#164F35`、`#4E2E5B`、`#5A4708`、`#1C466B` |

- 头像/标记不使用图片；若需要头像圆（如说话人 chip），用 24px 圆形，底为主色，内为说话人名字首字符（白色 12px/600）。
- 颜色只由 `role` 决定（同一 role 同色），不随改名变化；不同说话人必须可仅凭颜色+名字区分。

### 4.6 图标规范（内联 SVG）

- 统一规格：`viewBox="0 0 24 24"`，`fill="none"`，`stroke="currentColor"`，`stroke-width="1.75"`，`stroke-linecap="round"`，`stroke-linejoin="round"`，`aria-hidden="true"`，尺寸由 CSS `width/height` 控制（常用 16 / 18 / 20 / 40px）。图标定义集中在前端 `icons.js`（返回 SVG 字符串的 `icon(name, size)` 函数）。
- 必备图标清单（语义 → 名称）：
  `logo`（声波+文档）、`upload`（云上传）、`file-audio`（音频文件）、`clock`（排队/历史）、`loader`（spinner：圆弧，加 `animate` 旋转）、`check-circle`（完成）、`alert-triangle`（失败/演示提示）、`x-circle`（错误）、`trash`（删除）、`refresh`（重试/刷新）、`download`（导出）、`pencil`（改名）、`search`（搜索）、`x`（关闭/清除）、`check`（确认）、`chevron-down`（下拉）、`chevron-left` / `chevron-right`（分页）、`sparkles`（AI 摘要）、`list`（要点）、`square-check`（待办）、`tag`（关键词）、`sliders`（设置/默认引擎）、`mic`（说话人/录音）、`info`（提示）、`file-text`（TXT/MD）、`captions`（SRT）、`file-doc`（Word/DOCX）、`braces`（JSON）、`server`（云端）、`cpu`（本地）、`flask`（演示引擎，可用烧瓶/魔棒替代）。
- 禁止：图标字体（Font Awesome/iconfont）、外链 SVG/PNG、emoji 充当功能图标、`<img src="http...">`。

### 4.7 禁止项（硬性）

- 无构建步骤：不使用 npm、打包器、TypeScript、CSS 预处理器；直接书写可在现代 Chromium/Edge 运行的 ES2020+ 原生 JS 与 CSS。
- 无任何外部资源请求：无 CDN、无外链字体、无外链图片、无 Google Analytics 等；页面在断网环境（仅本机 127.0.0.1）下必须完整渲染。
- 动态文本（文件名、标题、转写文本、摘要、LLM 输出、错误消息）**必须**通过 `textContent` 或转义函数写入 DOM，禁止拼接 `innerHTML`（图标 SVG 常量除外）。
- 不使用 `alert()` / `prompt()` 作为主要交互（离开确认可用 `confirm()`）。

---

## 5. 系统架构

### 5.1 架构图

```mermaid
flowchart LR
  subgraph Browser["浏览器（Edge / Chromium）"]
    SPA["web/ 原生 SPA\nhash 路由 + fetch"]
  end
  subgraph Server["本机 FastAPI 进程 127.0.0.1:8765"]
    API["app/api/*\nhealth · settings · jobs · stats"]
    SVC["JobService\n创建/查询/重试/删除/改名"]
    Q["单工作线程队列\nqueue.Queue + threading.Thread"]
    PIPE["pipeline.run_job\nprobe → extract → transcribe → merge → summarize"]
    REG["engines.registry\nresolve(engine, settings)"]
    DEMO["DemoEngine"]
    LOCAL["LocalWhisperEngine\n(faster-whisper, 可选)"]
    CLOUD["CloudAsrEngine\n(httpx)"]
    SUMM["summarizer\nrule + llm(httpx)"]
    EXP["exporter\ntxt · srt · md · docx · json"]
    STATIC["静态托管\n/ → web/index.html\n/static/* → web/static/*"]
  end
  FS["data/\ncallscribe.db · uploads/ · work/ · models/"]
  EXT["用户配置的云端服务\n/audio/transcriptions · /chat/completions"]
  SPA -- "HTTP /api/* (同源)" --> API
  SPA -. "GET / , /static/*" .-> STATIC
  API --> SVC
  SVC --> FS
  SVC -- "enqueue(job_id)" --> Q
  Q --> PIPE
  PIPE --> REG
  REG --> DEMO
  REG --> LOCAL
  REG --> CLOUD
  PIPE --> SUMM
  API --> EXP
  SUMM -- "仅当已启用且已配置" --> EXT
  CLOUD -- "仅当已配置" --> EXT
  PIPE --> FS
  EXP --> FS
```

文字版（评审速读）：浏览器只与 `127.0.0.1:8765` 通信；FastAPI 路由层同步完成校验与数据库读写，任务通过**进程内单工作线程队列**串行处理；每个任务按固定阶段推进并持续把进度/阶段写回 SQLite；前端通过轮询 `GET /api/jobs*` 获取状态；导出在请求时由最新数据库状态即时生成并作为附件返回。

### 5.2 技术栈与版本约束

| 层 | 选型 | 说明 |
|---|---|---|
| 语言 | Python 3.13（`.venv` 固定于项目根） | 所有命令用 `.venv/Scripts/python.exe` |
| Web 框架 | FastAPI + Uvicorn（`uvicorn`，非 `[standard]` 亦可） | 纯 ASGI，单进程单 worker |
| 校验 | pydantic v2 + FastAPI 自带校验 | 响应模型需 `snake_case` |
| 数据库 | stdlib `sqlite3`（WAL、外键开启、`busy_timeout=5000`） | 单连接或每线程连接；写操作短事务 |
| 上传解析 | `python-multipart` | `POST /api/jobs` 使用 multipart |
| HTTP 客户端 | `httpx` | 仅用于云端 ASR 与 LLM |
| 音频 | `imageio-ffmpeg`（自带 ffmpeg 二进制）+ stdlib `wave` | 不依赖系统 ffmpeg |
| Word 导出 | `python-docx` | 1.2.x |
| 测试 | `pytest`（+ `fastapi.testclient` / `httpx`） | 使用 demo 引擎与临时数据目录 |
| 本地 ASR（可选） | `faster-whisper`（`requirements-asr.txt`） | 未安装不影响启动 |
| 前端 | 原生 HTML/CSS/JS（ES Modules） | 无构建、无依赖 |

依赖清单归属：`requirements.txt`（fastapi、uvicorn、python-multipart、httpx、python-docx、imageio-ffmpeg、pydantic>=2）、`requirements-dev.txt`（pytest，可选 pytest-cov）、`requirements-asr.txt`（faster-whisper）。以上文件由 backend-implementer 创建。

### 5.3 目录结构（约定）

```
<repo>/
├─ run.py                      # 入口：--host 127.0.0.1 --port 8765 --no-browser
├─ start.bat                   # Windows 一键启动（建 venv、装依赖、启动、开浏览器）
├─ requirements.txt / requirements-dev.txt / requirements-asr.txt
├─ app/
│  ├─ __init__.py              # __version__ = "0.1.0"
│  ├─ main.py                  # create_app(data_dir=None) 工厂 + app = create_app()；挂路由/静态/异常处理；lifespan 启动/停止工作线程
│  ├─ config.py                # 路径解析（CALLSCRIBE_DATA_DIR）、默认值、常量（允许扩展名、默认设置、语言/模型枚举）
│  ├─ db.py                    # 连接管理、schema 初始化、PRAGMA、迁移占位
│  ├─ errors.py                # AppError(code, message, status_code) + 统一异常处理器
│  ├─ schemas.py               # pydantic 请求/响应模型
│  ├─ api/
│  │  ├─ __init__.py           # api_router 汇总
│  │  ├─ health.py             # GET /api/health
│  │  ├─ settings.py           # GET/PUT /api/settings
│  │  ├─ jobs.py               # /api/jobs* 与导出
│  │  └─ stats.py              # GET /api/stats
│  ├─ services/
│  │  ├─ __init__.py
│  │  ├─ settings_service.py   # 读取/更新/校验设置，掩码计算
│  │  ├─ job_service.py        # CRUD、重试、改名、列表查询、统计
│  │  ├─ queue.py              # 单工作线程队列（start/stop/enqueue）
│  │  ├─ pipeline.py           # 阶段推进、进度写回、异常归类
│  │  ├─ audio.py              # 探测元信息、声道拆分/转码（ffmpeg）
│  │  ├─ summarizer.py         # 规则摘要 + LLM 摘要 + 回退
│  │  └─ exporter.py           # 五种格式渲染
│  └─ engines/
│     ├─ __init__.py
│     ├─ base.py               # 数据类与 ASREngine Protocol
│     ├─ registry.py           # get_engine / resolve_engine / 可用性汇总
│     ├─ demo.py               # DemoEngine
│     ├─ local_whisper.py      # LocalWhisperEngine（可 python -m app.engines.local_whisper --download-model small）
│     └─ cloud_asr.py          # CloudAsrEngine
├─ web/
│  ├─ index.html
│  └─ static/
│     ├─ css/app.css
│     └─ js/
│        ├─ app.js             # 入口：初始化、路由分发、全局状态、轮询调度
│        ├─ api.js             # fetch 封装、统一错误解析
│        ├─ router.js          # hash 路由解析
│        ├─ icons.js           # 内联 SVG 图标
│        ├─ format.js          # 时间/大小/时长格式化
│        ├─ views/workbench.js
│        ├─ views/history.js
│        └─ views/settings.js
├─ data/                       # 运行时（.gitignore 已忽略）
│  ├─ callscribe.db (+ -wal / -shm)
│  ├─ uploads/{job_id}/audio{ext}   # 原始上传文件（文件名由服务端生成）
│  ├─ work/{job_id}/                # 任务处理中间产物（转码 wav），任务结束即删除
│  └─ models/{model_name}/          # 本地 faster-whisper 模型目录（可选）
├─ docs/DESIGN.md · docs/API.md
├─ tests/ · scripts/
```

> 文件可按实现习惯微调命名，但 **`app/main.py` 必须提供 `create_app(data_dir: str | Path | None = None)` 工厂与模块级 `app`**，`web/index.html` 必须位于 `web/`，静态资源必须位于 `web/static/` 并通过 `/static/...` 访问。

### 5.4 配置与路径解析

- 项目根 `REPO_ROOT = Path(__file__).resolve().parent.parent`（即 `app/` 的父目录）。
- 数据目录：环境变量 `CALLSCRIBE_DATA_DIR` 非空 → `Path(env).expanduser().resolve()`；否则 `REPO_ROOT / "data"`。`create_app(data_dir=...)` 参数优先级最高。所有运行数据（DB、上传、中间产物、模型）都位于数据目录下，**不得写入仓库内其他位置**。
- 服务默认 `127.0.0.1:8765`；`run.py` 参数 `--host`、`--port`、`--no-browser`；未传 `--no-browser` 时在服务启动后约 1 秒用 `webbrowser.open(f"http://{host}:{port}/")` 打开浏览器（`--host 0.0.0.0` 时打开 `http://127.0.0.1:{port}/`）。
- 启动时确保目录存在：`data_dir`、`uploads/`、`work/`、`models/`。
- 启动时执行 DB 初始化（`CREATE TABLE IF NOT EXISTS ...`），并把遗留的 `queued`/`processing` 任务标记为失败（`error_code="INTERRUPTED"`，`error_message="服务重启导致任务中断，请点击重试"`，`stage="failed"`，`completed_at=now`，保留 `progress`）——这一「恢复」在 `create_app`/lifespan 启动阶段完成。
- 调试开关（可选）：环境变量 `CALLSCRIBE_DEMO_DELAY_MS`（默认 `0`）：demo 引擎每推进一个阶段前额外 `sleep` 该毫秒数，仅用于人工观察进度，不得影响默认行为与测试速度。

### 5.5 进程与并发模型

- 单进程、单 Uvicorn worker；**不要**使用 `--workers > 1`（队列与轮询在进程内）。
- 队列：`queue.Queue[str]`（存 job_id）+ 1 个 daemon 工作线程；FIFO，**并发 1**（同一时间只处理一个任务）。
- lifespan（FastAPI `asynccontextmanager`）：启动 → 初始化目录/DB/恢复遗留任务 → 启动工作线程；关闭 → 置停止标志、投递哨兵、`join(timeout=2)`、关闭 DB。测试用 `with TestClient(create_app(tmp_path)) as client:` 触发 lifespan。
- SQLite：工作线程与请求线程各自通过 `db.connect()` 获取连接；每次写操作独立短事务（`with conn:`）；启用 `PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA synchronous=NORMAL;`。
- 上传落盘：`POST /api/jobs` 内分块读取 `UploadFile`（每块 1 MiB），累计超过 `max_upload_mb * 1024 * 1024` 字节立刻中止并返回 413，同时删除已写入的部分文件；不得信任 `Content-Length`。落盘路径 `uploads/{job_id}/audio{ext}`（`ext` 为白名单内的小写扩展名，含点）。
- 任务处理与 HTTP 请求完全解耦：`POST /api/jobs` 只做校验、落盘、写库（`status=queued`）并入队，立即返回 202。

---

## 6. 转写管线

### 6.1 阶段、进度与写回时机

`jobs.status` 取值：`queued | processing | completed | failed`。
`jobs.stage` 取值：`queued | probing | extracting | transcribing | merging | summarizing | done | failed`。
`progress`：整数 0–100（只增不减；失败时保留失败瞬间的值；重试时重置为 0）。

| stage | 中文阶段名 | status | progress 区间 | `stage_message` 示例 | 说明 |
|---|---|---|---|---|---|
| `queued` | 排队等待 | `queued` | 0 | 排队等待中 | 入队/重试后的初始态 |
| `probing` | 解析音频 | `processing` | 1–8 | 正在解析音频信息 | 读取时长/声道/采样率，确定 `audio_mode` |
| `extracting` | 转码预处理 | `processing` | 8–20 | 正在转码音频 | 需要时用 ffmpeg 解码为 16 kHz 单声道 PCM WAV（每声道一个）；demo 引擎可跳过（进度直接由 8 → 20） |
| `transcribing` | 语音转写 | `processing` | 20–80 | 正在转写（第 1/2 声道） | 调用引擎；引擎回调 0–100 映射到本区间（双声道时第 1 声道占 20–50，第 2 声道占 50–80） |
| `merging` | 合并分段 | `processing` | 80–88 | 正在合并时间轴 | 排序、合并相邻同说话人片段、重排索引、截断到时长内 |
| `summarizing` | 生成摘要 | `processing` | 88–98 | 正在生成摘要 | 规则摘要或 LLM 摘要（失败自动回退） |
| `done` | 完成 | `completed` | 100 | 转写完成 | 写入 segments/speakers/summary |
| `failed` | 失败 | `failed` | 保留 | —（使用 `error_message`） | 写入 `error_code` / `error_message` |

- 每个阶段开始时**先写库再执行**：`status`、`stage`、`stage_message`、`started_at`（首次进入 processing 时）、`progress`、`updated_at`、`engine_used`（引擎解析完成后立即写入，供 UI 在转写阶段就显示演示提示条）。
- 进入 `completed` 时同一事务内写入 `status=completed`、`stage=done`、`progress=100`、`completed_at=now`、`updated_at=now`、摘要与 `transcript_text`；`segments`/`speakers` 先写后提交。
- 失败时写入 `status=failed`、`stage=failed`、`error_code`、`error_message`（中文、面向用户、不含密钥/堆栈）、`completed_at=now`、`updated_at=now`。任何未捕获异常一律归类为 `INTERNAL_ERROR`，工作线程绝不退出。

### 6.2 处理时序

```mermaid
sequenceDiagram
    participant FE as 浏览器 SPA
    participant API as FastAPI 路由
    participant DB as SQLite
    participant Q as 工作线程队列
    participant P as pipeline
    participant E as 引擎(local/cloud/demo)
    participant S as summarizer

    FE->>API: POST /api/jobs (multipart: file, title?, engine?, language?)
    API->>API: 扩展名校验 / 大小校验(分块读盘)
    API->>DB: INSERT jobs (status=queued, stage=queued, progress=0)
    API->>Q: enqueue(job_id)
    API-->>FE: 202 JobDetail
    loop 每 800ms（任务未终态时）
        FE->>API: GET /api/jobs/{id}
        API->>DB: SELECT job + speakers + segments
        API-->>FE: 200 JobDetail
    end
    Q->>P: run_job(job_id)
    P->>DB: status=processing, stage=probing, progress=1
    P->>P: audio.probe() → duration_ms/channels/sample_rate/audio_mode
    P->>DB: 写回元信息, stage=extracting, progress=8
    P->>E: (需要转码时) audio.extract_tracks() → work/{id}/ch0.wav, ch1.wav
    P->>DB: stage=transcribing, progress=20
    P->>E: resolve_engine(engine_requested, settings) → 写 engine_used/is_demo
    P->>E: transcribe(...) 逐声道/逐段回调进度
    E-->>P: TranscribeResult(engine, language, raw_segments)
    P->>DB: stage=merging, progress=80
    P->>P: 合并/排序/重建索引 → speakers + segments
    P->>DB: 写入 speakers、segments、transcript_text；stage=summarizing, progress=88
    P->>S: summarize(segments, speakers, duration_ms, is_dual, settings)
    S-->>P: summary(source=llm|rule, ...)
    P->>DB: status=completed, stage=done, progress=100, summary_json, completed_at
    FE->>API: GET /api/jobs/{id}
    API-->>FE: 200 JobDetail (completed, is_demo, summary, segments)
```

### 6.3 音频探测（`app/services/audio.py`）

输入：落盘后的原始音频文件路径 + 扩展名。输出 `AudioInfo(duration_ms, channels, sample_rate, audio_mode)`。

1. **WAV 优先走 stdlib**：扩展名为 `.wav` 时先尝试 `wave.open(path, "rb")` 读取 `getnchannels()`、`getframerate()`、`getnframes()` → `duration_ms = floor(nframes * 1000 / framerate)`。抛出 `wave.Error`/`EOFError`（如浮点 WAV、损坏文件）→ 转入 ffmpeg 路径。
2. **ffmpeg 路径**：`import imageio_ffmpeg; exe = imageio_ffmpeg.get_ffmpeg_exe()`；运行 `[exe, "-hide_banner", "-i", path]`（不指定输出，ffmpeg 以非 0 退出但 stderr 含完整媒体信息）。从 stderr 解析：
   - 时长：正则 `Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)` → 毫秒。
   - 声道数：正则 `(\d+)\s+Hz,\s*[^,]+,\s*([^,\n]+)`，第三段包含 `mono` → 1；`stereo` → 2；`N channels` → N。
   - 采样率：同上的 `(\d+)\s+Hz`。
   - 解析失败或无音频流 → `AppError("UNSUPPORTED_AUDIO", "音频文件无法解析，请确认文件完整且为受支持的音频格式")`。
   - `imageio_ffmpeg` 不可用或 `get_ffmpeg_exe()` 抛错且文件非 WAV → `FFMPEG_MISSING`。
3. `audio_mode` 规则：`channels >= 2` → `"dual"`；`channels == 1` → `"mono"`。`duration_ms` 最少为 0；若 `duration_ms <= 0` → `UNSUPPORTED_AUDIO`。

辅助：`ffmpeg_available()` 返回 `{available, source, version, path}` 供 `/api/health` 使用（版本通过 `ffmpeg -version` 首行解析缓存，失败不抛错）。

### 6.4 双声道 / 单声道规则

| 条件 | audio_mode | 分轨 | 说话人 | 默认名 | `speaker_id` → `role` | 颜色 |
|---|---|---|---|---|---|---|
| `channels >= 2` | `dual` | 声道 0（左）与声道 1（右）各自独立解码为 16 kHz 单声道 WAV 并各自转写；第 3 声道及以后忽略 | 2 个 | 声道 0 =「坐席」，声道 1 =「客户」 | `spk0` → `agent`；`spk1` → `customer` | 青 / 赭 |
| `channels == 1` | `mono` | 单轨转写（整段文件） | 1 个 | 「说话人 1」 | `spk0` → `speaker` | 靛蓝 |

- 仅按声道数判断，**不做**「双声道内容相同则视为单声道」之类的音频分析（真实人声分离不在本期范围）。
- 转码命令（参考实现，任选等价写法，输出必须是 16 kHz、单声道、`pcm_s16le` 的 WAV 到 `work/{job_id}/`）：
  - 双声道：
    `ffmpeg -hide_banner -loglevel error -y -i input -filter_complex "[0:a]pan=mono|c0=c0[a0];[0:a]pan=mono|c0=c1[a1]" -map "[a0]" -ar 16000 -ac 1 -c:a pcm_s16le ch0.wav -map "[a1]" -ar 16000 -ac 1 -c:a pcm_s16le ch1.wav`
  - 单声道：`ffmpeg -hide_banner -loglevel error -y -i input -vn -ar 16000 -ac 1 -c:a pcm_s16le mono.wav`
  - 转码失败 → `UNSUPPORTED_AUDIO`（若进程无法启动 → `FFMPEG_MISSING`）。
  - demo 引擎不需要转码产物（只读 `AudioInfo`），`extracting` 阶段直接跳过；但任务仍按顺序经过该阶段（写库 `stage=extracting`、progress 8→20）。
- 原始上传文件始终保留在 `uploads/{job_id}/audio{ext}`（不转码、不覆盖）；`work/{job_id}/` 在任务结束（成功或失败）后清理。

### 6.5 时间轴合并规则（`merging` 阶段）

引擎返回的 `RawSegment(start, end, text, channel, speaker_id)`，`start/end` 为相对整段音频的秒（float）。合并算法（必须确定性）：

1. 丢弃 `text.strip() == ""` 的片段；`start = max(0, start)`，`end = min(max(end, start), duration_sec)`；若 `end - start < 0.05` 且文本非空，则 `end = min(duration_sec, start + 0.05)`。
2. 按 `(start, channel, end)` 升序排序（`channel` 小者在前，保证同一时刻坐席先开口）。
3. 相邻合并：对排序后序列，若相邻两段 `speaker_id` 相同、`文本` 拼接长度 ≤ 400 字、`next.start - cur.end <= 0.5s` 且合并后时长 `next.end - cur.start <= 20s`，则合并为一段（`text = cur.text + 按需补一个空格?` → 中文直接拼接，**不插入空格**；`end = next.end`）。
4. 按最终顺序重排 `index = 0..n-1`；API 输出 `start = round(start, 2)`、`end = round(end, 2)`；DB 存 `start_ms = round(start*1000)`、`end_ms = round(end*1000)`。
5. `transcript_text` = 所有段 `text` 用 `"\n"` 拼接（不含说话人名，用于搜索）。

- 单声道同样走上述排序与相邻合并（同一 `spk0`，间隔 ≤ 0.5s 且合并后 ≤ 20s 的片段会自然合并）。
- 时间字符串规则（UI 与 TXT/MD/DOCX）：`mm:ss`（< 1 小时）或 `h:mm:ss`（≥ 1 小时），秒向下取整；SRT 固定 `HH:MM:SS,mmm`。

---

## 7. 引擎抽象

### 7.1 数据结构（`app/engines/base.py`）

```python
@dataclass
class AudioInfo:
    duration_ms: int
    channels: int
    sample_rate: int
    audio_mode: str  # "dual" | "mono"

@dataclass
class RawSegment:
    start: float      # 秒
    end: float        # 秒
    text: str
    channel: int      # 0 或 1
    speaker_id: str   # "spk0" | "spk1"

@dataclass
class TranscribeRequest:
    job_id: str
    audio_path: Path          # 原始上传文件
    work_dir: Path            # work/{job_id}/（仅 demo 可能为空目录）
    audio_info: AudioInfo
    tracks: list[tuple[int, str, Path]]  # [(speaker_id, role, wav_path)]，按声道升序；demo 可为空
    language: str             # "auto" | zh | en | ja | ko | yue
    model: str                # 本地模型名 或 云端模型名
    settings: AppSettings     # 云端 base_url / api_key 等

@dataclass
class TranscribeResult:
    engine: str               # "local" | "cloud" | "demo"
    language: str             # 生效语言（demo 固定 "zh"）
    segments: list[RawSegment]
    raw: dict | None = None   # 可选调试信息（不入库）

@dataclass
class EngineStatus:
    available: bool
    reason: str | None        # NOT_INSTALLED | MODEL_MISSING | NOT_CONFIGURED | IMPORT_ERROR | None
    message: str              # 中文一句话
    hint: str | None          # 启用指引（命令/步骤），可用时可为 None

class ASREngine(Protocol):
    name: str
    def status(self, settings: AppSettings) -> EngineStatus: ...
    def transcribe(self, req: TranscribeRequest,
                   progress_cb: Callable[[int], None]) -> TranscribeResult: ...
```

- `progress_cb(percent)`：单个任务维度的 0–100 进度（`pipeline` 将其映射到 `progress` 的 20–80 区间；双声道时 pipeline 把第 1 声道回调映射到 20–50、第 2 声道映射到 50–80）。
- `registry.get_engine(name)` 返回单例；`registry.resolve_engine(requested, settings)` 返回 `(engine_name, EngineStatus)`，规则见 §7.3。

### 7.2 `EngineStatus` 可用性判定（同一结果同时用于 `/api/health`、`/api/settings.engine_status` 与任务解析）

**local（faster-whisper）**
1. `import faster_whisper` 失败（`ImportError` 或依赖缺失导致的任何 `Exception`）→ `available=false, reason="NOT_INSTALLED", message="未安装 faster-whisper，本地引擎不可用", hint="在项目根执行：.venv\\Scripts\\python.exe -m pip install -r requirements-asr.txt（或 pip install faster-whisper），完成后重启 CallScribe。"`
2. 已安装但模型目录不存在 → `reason="MODEL_MISSING", message="未找到本地模型 {model}（需要 data/models/{model}/model.bin）", hint="执行 .venv\\Scripts\\python.exe -m app.engines.local_whisper --download-model {model} 下载模型（首次约需联网，耗时取决于网速），或将已下载的 CTranslate2 模型目录放到 data/models/{model}/ 后重启服务。"`
   - 模型目录解析顺序：环境变量 `CALLSCRIBE_WHISPER_MODEL_DIR`（存在则用之）→ `{data_dir}/models/{model}`；目录内存在 `model.bin` 视为就绪。
3. 否则 `available=true, reason=null, message="本地 faster-whisper 可用（模型：{model}）", hint=null`。
- 判定必须**轻量**：只做 import 探测（可缓存结果，但设置 `local_model` 变化后需重新判定模型目录）与文件存在性检查，**不得**加载模型或联网。

**cloud（OpenAI 兼容 ASR）**
- 已配置 = `cloud_asr.base_url` 非空 且 `cloud_asr.api_key` 已保存 且 `cloud_asr.model` 非空。
- 已配置 → `available=true, reason=null, message="云端 ASR 已配置（{base_url}，模型 {model}）", hint=null`；未配置 → `available=false, reason="NOT_CONFIGURED", message="云端 ASR 尚未配置（需要 Base URL、API Key 与模型名）", hint="在「设置 → 云端 ASR」中填写 OpenAI 兼容服务的 Base URL、API Key 与模型名后保存。"`
- **不发起任何网络请求**判定可用性（离线也能瞬时返回）。

**demo**
- 恒为 `available=true, reason=null, message="离线演示引擎可用（生成演示数据，非真实语音识别结果）", hint=null`。

### 7.3 auto 解析优先级（冻结）

任务创建时记录 `engine_requested`：请求表单 `engine` 字段（合法值 `auto|local|cloud|demo`）> 否则取 `settings.default_engine`。

处理开始（`transcribing` 阶段入口）时解析，并写回 `engine_used` 与 `is_demo`：

1. 若 `engine_requested != "auto"` → 直接使用该引擎；若其 `available == false` → 任务失败：`error_code="ENGINE_UNAVAILABLE"`，`error_message = "{message}。{hint}"`（无 hint 时只用 message）。**显式指定的引擎不可用时不得静默回退到 demo。**
2. 若 `engine_requested == "auto"`：
   1. `local.status().available == true` → 使用 `local`；
   2. 否则 `cloud.status().available == true` → 使用 `cloud`；
   3. 否则 → 使用 `demo`。
- `is_demo = (engine_used == "demo")`；`engine_used` 在 `transcribing` 开始前写入数据库（即使随后转写失败，`engine_used` 仍保留已选引擎）。
- `/api/health.auto_engine` = 按 auto 规则此刻会选中的引擎名；`demo_mode = (auto_engine == "demo")`。
- 解析使用**任务出队开始处理时**的最新设置；`engine_requested` 不随设置变化而改变。

### 7.4 demo 引擎规范（确定性，必须逐字遵循）

**目的**：不依赖模型/网络/ffmpeg，为离线演示、UI 验收与自动化测试提供稳定可复现的中文客服通话转写。**它不是真实语音识别**，所有输出必须带 `engine_used="demo"`、`is_demo=true`。

**确定性输入**：仅 `audio_info.duration_ms` 与 `audio_info.channels`（与文件名、文件内容、时间无关）。同一 `(duration_ms, channels)` 必须产生完全相同的分段（文本与起止时间）。

**种子**：
```python
digest = hashlib.sha256(f"callscribe-demo-v1:{duration_ms}:{channels}".encode("utf-8")).digest()
seed = int.from_bytes(digest[:8], "big")
```

**分段数量与时间轴**：
```python
avg_turn_ms = 3200 + (seed % 1200)                 # 3200..4399 ms
n = max(1, min(40, round(duration_ms / avg_turn_ms)))
n = min(n, max(1, duration_ms // 600))             # 极短音频时减少段数，保证每段至少约 0.6s
cursor_ms = 0
for i in range(n):
    jitter = ((seed >> (i % 16)) % 801) - 400      # -400..+400 ms
    dur_i = max(1200, min(6000, avg_turn_ms + jitter))
    gap = 150 + ((seed >> ((i * 3) % 24)) % 301)   # 150..450 ms
    start_ms = cursor_ms
    end_ms = min(duration_ms, start_ms + dur_i)
    if i > 0 and end_ms - start_ms < 600:          # 末尾剩余不足 600ms：并入上一段
        break
    ... 输出该段 ...
    cursor_ms = end_ms + gap
    if cursor_ms >= duration_ms:
        break
```
- 每段 `start = start_ms / 1000`、`end = end_ms / 1000`（最终按 §6.5 四舍五入到 2 位小数并转回毫秒存库）。单段时长范围 0.6–6.0 s，段间空隙 0.15–0.45 s，总时长不超过 `duration_ms`。
- 说话人分配：`audio_mode == "dual"` → 第 `i` 段（从 0 计）偶数用 `spk0`/`channel=0`，奇数用 `spk1`/`channel=1`；`audio_mode == "mono"` → 全部 `spk0`/`channel=0`。
- 每段 `text` 从下列固定台词库循环取用（下标 `(offset + k) % len(库)`，`offset = seed % len(库)`；`dual` 时 `k = i // 2` 分别对坐席库/客户库取用；`mono` 时 `k = i`）：
  - `AGENT_LINES`（16 条，坐席）：
    1. 您好，很高兴为您服务，请问有什么可以帮您？
    2. 好的，我这边已经看到您的账户信息，请您稍等，我帮您核实一下账单。
    3. 您反映的套餐费用问题我已经记录下来了，稍后会为您提交核查。
    4. 根据系统显示，您本月有一笔三十八元的增值服务费用。
    5. 这项业务需要您本人确认后才能办理，我这边可以帮您登记回访。
    6. 建议您先检查一下宽带设备的指示灯状态，我稍后为您安排远程检测。
    7. 如果您方便的话，请您提供一下订单编号，我帮您查询退款进度。
    8. 退款一般会在三到五个工作日内原路退回到您的支付账户，请您留意到账通知。
    9. 我这边已经帮您提交了优惠续费申请，预计两小时内生效。
    10. 非常抱歉给您带来不便，我会把您的情况反馈给相关部门进行处理。
    11. 请问您还需要办理停机保号业务吗？我这边可以马上为您操作。
    12. 好的，已经为您预约了明天上午的维修师傅上门，请您保持电话畅通。
    13. 另外提醒您，请勿向任何人透露短信验证码和密码。
    14. 感谢您的来电，若还有其他问题可以随时拨打客服热线，祝您生活愉快。
    15. 您可以通过订单页面查看退款进度，我这边也会同步跟进处理结果。
    16. 请您稍等片刻，我正在为您查询最新的优惠活动详情。
  - `CUSTOMER_LINES`（16 条，客户）：
    1. 你好，我想咨询一下这个月的账单为什么比平时多了三十多块。
    2. 我上个月明明已经取消了这个套餐，怎么还在扣费？
    3. 我家的宽带从昨天晚上开始就一直连不上网，路由器灯一直是红色的。
    4. 那你们什么时候能帮我处理好？我已经等了两天了。
    5. 好的，那麻烦你帮我查一下订单编号，我这边报给你。
    6. 我之前的退款申请提交了一周，到现在还没有到账。
    7. 这个优惠续费的活动我可以参加吗？需要怎么确认？
    8. 我同意办理停机保号，需要提供什么资料？
    9. 能不能帮我预约一个上门维修的时间？最好明天上午。
    10. 你们这个扣费确实不太合理，我希望尽快给我一个处理结果。
    11. 好的，那我等你们的回访电话，谢谢。
    12. 我还有一个问题，发票要怎么开？
    13. 麻烦你帮我确认一下，退款是原路退回到银行卡吗？
    14. 明白了，谢谢你这么耐心地帮我处理。
    15. 我的手机刚刚收到了验证码，需要念给你听吗？
    16. 请问这个优惠活动到什么时候结束？我想再考虑一下。
  - `MONO_LINES`（10 条，单声道「说话人 1」）：
    1. 您好，这里是客服中心，您的来电我们已经收到，正在为您转接人工坐席。
    2. 本次通话将用于处理您的账单咨询，通话内容会被记录以便后续跟进。
    3. 系统显示您本月账单金额为一百二十八元，其中包含三十八元的增值服务费用。
    4. 您提到的宽带故障我们已经登记，维修人员会尽快与您联系预约上门时间。
    5. 关于退款申请，我们已提交至财务部门处理，预计三到五个工作日到账。
    6. 请您准备好订单编号和身份信息，以便我们核实后为您办理后续业务。
    7. 优惠续费的活动需要在今天之内确认，逾期将恢复原价。
    8. 如果需要办理停机保号，请稍后按照短信提示操作。
    9. 感谢您的耐心等待，如果您还有其他问题，请随时联系我们。
    10. 以上是本次通话的全部内容，祝您生活愉快。
- 输出：`TranscribeResult(engine="demo", language="zh", segments=[RawSegment(...)])`；`raw=None`。
- 进度回调：每生成一段调用 `progress_cb(int(100 * (i + 1) / n))`（可选，映射后不影响最终进度）。
- 禁止随机数模块（`random`）或时间相关输入参与生成；需要「伪随机」只能用上述 `seed` 的位运算。
- demo 不读取音频内容，不校验音频是否真实可听（元信息探测阶段仍会校验文件可解析，损坏文件依然失败）。

### 7.5 本地 faster-whisper 引擎（`local`）

- 延迟加载：`from faster_whisper import WhisperModel`；`model = WhisperModel(model_dir_or_name, device="cpu", compute_type="int8")`，按 `(model_name, compute_type)` 缓存实例（工作线程单线程使用，无需额外锁）。
- 转写：对每个 `(speaker_id, role, wav_path)` 调 `model.transcribe(str(wav_path), language=None if language=="auto" else language, vad_filter=True, beam_size=5)`；返回 `segments` 迭代器（`seg.start/end/text`）与 `info`（`info.language`、`info.duration`）。迭代过程中以 `seg.end / track_duration` 回调进度。
- 语言：`language == "auto"` 时取 `info.language` 作为结果 `language`；否则使用请求语言。
- 声道：`tracks` 由 pipeline 提供（dual 两条、mono 一条）；各声道片段的 `start/end` 为该声道相对整段文件的时间（同源同长，无需偏移）。
- 异常：模型加载/推理失败的**任何异常** → `AppError("LOCAL_ASR_ERROR", "本地 faster-whisper 转写失败：{简短原因}")`。
- 模型下载 CLI：`python -m app.engines.local_whisper --download-model <name>` → 用 `huggingface_hub.snapshot_download(repo_id=f"Systran/faster-whisper-{name}", local_dir=<data_dir>/models/<name>)`；失败时打印中文指引并以非 0 退出。该模块被 `import` 时不得触发下载或模型加载。

### 7.6 云端 ASR 引擎（`cloud`）

- 端点：`POST {base_url.rstrip('/')}/audio/transcriptions`（`base_url` 形如 `https://api.openai.com/v1`）。
- 请求（`httpx.Client(timeout=httpx.Timeout(120.0, connect=10.0))`），`multipart/form-data`：
  - `file`：`("audio.wav", wav_bytes, "audio/wav")`（transcribe 阶段把每轨 WAV 以字节形式上传；文件较大的解码由服务端处理）
  - `model`：`settings.cloud_asr.model`
  - `response_format`：`verbose_json`
  - `language`：`language` 不为 `"auto"` 时附带（ISO 639-1，如 `zh`、`en`）
  - 请求头 `Authorization: Bearer {api_key}`
- 解析：优先读取响应 JSON 的 `segments` 数组（每项 `start`、`end`、`text`）→ 各段 `speaker_id`/`channel` 取当前声道；若响应无 `segments`（部分兼容服务忽略 `verbose_json` 只返回 `text`）→ 生成单段 `(0, track_duration, text)`；响应非 JSON 或缺少 `text`/`segments` → `CLOUD_ASR_ERROR`。
- 语言：`language == "auto"` 时取响应 `language` 字段，缺失则 `"auto"`。
- 错误：连接失败/超时/非 2xx → `AppError("CLOUD_ASR_ERROR", "云端 ASR 调用失败：{HTTP 状态码或异常类型}；{响应体前 200 字符，去掉换行}")`；**不得**把 `Authorization` 或 API Key 写入错误消息与日志。
- 双声道：对 ch0、ch1 各调用一次（顺序），进度按 50/50 映射。

### 7.7 摘要（`app/services/summarizer.py`）

摘要对象字段（固定）：`summary`(str)、`key_points`(list[str])、`action_items`(list[str])、`keywords`(list[str])、`source`(`"rule"`|`"llm"`)、`generated_at`(ISO 8601 UTC)；可选：`model`(str，仅 llm)、`fallback_reason`(str，仅 LLM 失败回退时为 rule 附加)。

**触发规则**：`settings.llm.enabled == true` 且 `llm.base_url`、`llm.api_key`、`llm.model` 均已配置 → 尝试 LLM；否则直接规则摘要。LLM 调用任何失败（超时、网络、非 2xx、非 JSON、字段缺失/类型错误、`summary` 为空）→ 回退规则摘要，附加 `fallback_reason`（如「AI 摘要调用超时，已回退规则摘要」「AI 摘要返回格式无法解析，已回退规则摘要」「AI 摘要服务返回 HTTP 401，已回退规则摘要」），**任务仍为 completed**。

#### 7.7.1 规则版摘要算法（确定性）

输入：有序 `segments`（含 `speaker_id`、`speaker_name`、`role`、`text`）、`speakers`、`duration_ms`、`audio_mode`、`language`。

1. **分句**：对每段文本按 `。！？!?；;\n` 切分为句子，去除首尾空白与空句；每句保留 `(speaker_name, sentence)`，句末标点保留。
2. **关键词**（`keywords`）：内置有序词表
   `["账单","套餐","扣费","费用","增值服务","退款","订单","到账","宽带","网络","故障","维修","上门","预约","停机","保号","续费","优惠","活动","发票","验证码","密码","回访","投诉","核查"]`
   统计每个词在所有段文本中的出现次数（`str.count`，允许重叠不计，简单子串计数即可）；按 `(-count, 词表下标)` 排序，取前 **6** 个词（count ≥ 1）；无命中时 `keywords = ["通话记录"]`。
3. **action_items**：对全部句子（不限说话人），若句子（`strip()` 后）满足：长度 8–48 字，且包含触发词之一 `["请","需要","麻烦","建议","务必","记得","稍后","回访","安排","预约","确认","提交","发送","核实","办理","准备","留意"]` → 作为候选，格式化为 `f"{speaker_name}：{句子}"`；按出现顺序去重（相同句子只保留第一次），取前 **5** 条；不足则返回已有条数（可为空数组）。
4. **key_points**：优先从 `role in ("agent","speaker")` 的句子中按出现顺序选取「包含至少一个已命中关键词」或包含 `["建议","需要","预计","显示","提醒","登记","提交","预约","处理"]` 之一的句子；每句截取前 **40** 个字符（超出加「…」），去重，最多 **5** 条；若不足 3 条，用其余句子（任意说话人，按出现顺序）截取 40 字补足到 3 条或取完为止；若全部句子为空 → `key_points = []`。
5. **summary**：按固定模板生成：
   - 说话人分布 `dist`：`dual` → `f"坐席 {a} 段 / 客户 {c} 段"`（`a`、`c` 分别为 `spk0`、`spk1` 的段数；说话人名被改名后仍用「坐席/客户」身份词）；`mono` → `f"说话人 1 {n} 段"`。
   - 主语：`f"本次通话时长 {mm:ss}，共 {n} 段发言（{dist}）"`（`mm:ss` 规则同 §6.5，演示用 `00:01:00` 形式）。
   - 主题：`keywords` 前两个 `k1`、`k2`（只有一个时只用 `k1`）→ `f"，内容主要围绕{k1}、{k2}等主题展开。"`（仅一个时：`f"，内容主要围绕{k1}展开。"`）。
   - 若 `action_items` 非空追加 `f"识别到 {len(action_items)} 项待跟进/待办事项。"`；否则追加 `"未识别到明确的待办事项。"`
   - `summary` 总长不超过 200 字。
6. `source="rule"`，`generated_at = utc_now_iso()`（秒精度 `YYYY-MM-DDTHH:MM:SSZ`）。

#### 7.7.2 LLM 版摘要

- 端点：`POST {llm.base_url.rstrip('/')}/chat/completions`，`Authorization: Bearer {api_key}`，`timeout = httpx.Timeout(30.0, connect=5.0)`，`temperature: 0.2`，`messages`：
  - `system`：
    ```
    你是 CallScribe 的通话摘要助手。请阅读客服通话的转写文本，只输出一个 JSON 对象，不要输出任何解释或 Markdown 代码块。JSON 必须包含且仅包含以下字段：
    {"summary": "80-160 字的中文通话概述", "key_points": ["3-5 条关键要点"], "action_items": ["0-5 条待办或承诺事项，以「责任人：事项」格式"], "keywords": ["3-6 个主题关键词"]}
    要求：只依据转写内容，不得编造；保持中文；字符串数组中每个元素为一行。
    ```
  - `user`：`f"通话时长：{mm:ss}\n说话人：{names}\n转写文本：\n{transcript}"`，其中 `transcript` 为按 §6.5 时间格式逐行 `[{ts}] {speaker_name}：{text}` 拼接，**最多取前 12000 个字符**（超出截断并在末尾加 `\n（后文已截断）`）。
- 响应解析：取 `choices[0].message.content`；依次 `strip()` → 去掉首尾的 ```` ```json ```` / ```` ``` ```` 围栏 → 截取第一个 `{` 到最后一个 `}` → `json.loads`。校验：`summary` 为非空字符串；`key_points`、`action_items`、`keywords` 为字符串数组（元素 `str()` 后 `strip()` 并过滤空串；`action_items` 允许空数组；`key_points`、`keywords` 缺失时分别置空数组）；字段级不合规视为解析失败。清洗后返回：`summary`(strip)、`key_points` 最多 6 条、`action_items` 最多 5 条、`keywords` 最多 8 条；`source="llm"`、`model=llm.model`、`generated_at=utc_now_iso()`，**无** `fallback_reason`。
- 错误消息不得包含 API Key；`fallback_reason` 为固定中文短句（见上），不拼接响应体原文。

---

## 8. 数据模型（SQLite）

文件：`{data_dir}/callscribe.db`。初始化时执行（`IF NOT EXISTS`），每次连接设置 PRAGMA（§5.5）。所有时间列为 ISO 8601 UTC 字符串（`YYYY-MM-DDTHH:MM:SSZ`，秒精度，无微秒）；布尔列为 INTEGER `0/1`。

```sql
CREATE TABLE IF NOT EXISTS jobs (
    id                 TEXT PRIMARY KEY,                 -- uuid4().hex（32 位小写十六进制）
    title              TEXT NOT NULL,                    -- 默认 = 原始文件名去扩展名（≤120 字符）
    original_filename  TEXT NOT NULL,                    -- 客户端原始文件名（仅用于展示/搜索，不用于路径）
    file_ext           TEXT NOT NULL,                    -- 小写含点，如 ".wav"
    file_size          INTEGER NOT NULL,                 -- 字节
    stored_path        TEXT NOT NULL,                    -- 相对 data_dir，如 "uploads/{id}/audio.wav"
    duration_ms        INTEGER,                          -- 探测后写入
    channels           INTEGER,                          -- 探测后写入
    sample_rate        INTEGER,                          -- 探测后写入
    audio_mode         TEXT,                             -- 'dual' | 'mono' | NULL
    status             TEXT NOT NULL DEFAULT 'queued',   -- queued | processing | completed | failed
    stage              TEXT NOT NULL DEFAULT 'queued',   -- queued|probing|extracting|transcribing|merging|summarizing|done|failed
    stage_message      TEXT NOT NULL DEFAULT '排队等待中',
    progress           INTEGER NOT NULL DEFAULT 0,       -- 0..100
    engine_requested   TEXT NOT NULL DEFAULT 'auto',     -- auto | local | cloud | demo
    engine_used        TEXT,                             -- local | cloud | demo | NULL
    is_demo            INTEGER NOT NULL DEFAULT 0,       -- 0/1
    language           TEXT,                             -- 生效语言（如 "zh"），请求值在请求中不留存
    transcript_text    TEXT NOT NULL DEFAULT '',         -- 全文（各段 text 以 \n 拼接），用于搜索
    summary_json       TEXT,                             -- 摘要对象 JSON（§7.7 字段）
    error_code         TEXT,
    error_message      TEXT,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    started_at         TEXT,
    completed_at       TEXT
);

CREATE TABLE IF NOT EXISTS speakers (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id        TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    speaker_id    TEXT NOT NULL,                 -- "spk0" | "spk1"
    name          TEXT NOT NULL,                 -- 当前展示名（改名后更新）
    default_name  TEXT NOT NULL,                 -- "坐席" | "客户" | "说话人 1"
    role          TEXT NOT NULL,                 -- agent | customer | speaker
    channel       INTEGER NOT NULL DEFAULT 0,    -- 0 | 1
    UNIQUE (job_id, speaker_id)
);

CREATE TABLE IF NOT EXISTS segments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    idx         INTEGER NOT NULL,                -- 0 起始，对应 API 的 index
    start_ms    INTEGER NOT NULL,
    end_ms      INTEGER NOT NULL,
    speaker_id  TEXT NOT NULL,                   -- 关联 speakers.speaker_id
    text        TEXT NOT NULL,
    UNIQUE (job_id, idx)
);

CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,                -- 见 §8.1
    value       TEXT NOT NULL,                   -- JSON 编码的字符串/数字/布尔
    updated_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_status_created ON jobs (status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs (created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_segments_job_idx ON segments (job_id, idx);
CREATE INDEX IF NOT EXISTS idx_speakers_job ON speakers (job_id, speaker_id);
```

说明：
- `speakers.name` 是唯一可变的名字来源；API 返回的 `segments[].speaker_name` 与 `speakers[].name` 在读取时由 `speakers` 表联查得到（**不冗余存储**在 `segments` 中），因此改名后所有分段、列表、导出一致生效。
- `transcript_text` 不含说话人前缀；说话人改名**不**修改 `transcript_text`（搜索按说话人名不在需求内）。
- 删除任务：单事务删除 `segments`、`speakers`、`jobs` 行，并 `shutil.rmtree(uploads/{id})` 与 `work/{id}`（忽略不存在）。
- 搜索：`(title LIKE ? ESCAPE '\' OR original_filename LIKE ? ESCAPE '\' OR transcript_text LIKE ? ESCAPE '\')`，转义 `\`、`%`、`_`；ASCII 大小写不敏感（SQLite LIKE 默认行为），中文按子串匹配。MVP 不上 FTS5。

### 8.1 设置项与默认值（`settings` 表，key → value）

| key | 类型 | 默认值 | 校验 |
|---|---|---|---|
| `default_engine` | string | `"auto"` | 枚举 `auto|local|cloud|demo` |
| `language` | string | `"auto"` | 枚举 `auto|zh|en|ja|ko|yue` |
| `local_model` | string | `"small"` | 枚举 `tiny|base|small|medium|large-v3` |
| `cloud_asr_base_url` | string | `""` | 空串或 `http://`/`https://` 开头，≤ 300 字符，保存时去尾部 `/` |
| `cloud_asr_api_key` | string | `""` | 保存时 `strip()`；≤ 512 字符（**永不明文返回**） |
| `cloud_asr_model` | string | `"whisper-1"` | 非空，1–100 字符 |
| `llm_enabled` | bool | `false` | 布尔 |
| `llm_base_url` | string | `""` | 同 `cloud_asr_base_url` |
| `llm_api_key` | string | `""` | 同 `cloud_asr_api_key`（**永不明文返回**） |
| `llm_model` | string | `"gpt-4o-mini"` | 非空，1–100 字符 |
| `max_upload_mb` | int | `200` | 整数 1–1024 |

- 首次启动（表为空）时写入上述默认值；缺失的 key 读取时按默认值补齐（不强制回写）。
- 设置写入采用「部分更新」：PUT 只覆盖请求体中出现且合法的字段；未出现字段保持原值；整体在一个事务内完成。
- 保存后立即对后续读取生效（`/api/settings`、`/api/health`、新入队任务、摘要阶段）——不缓存设置对象，或在每次写入后失效缓存。

### 8.2 API Key 掩码规则（永不明文外泄）

- 存储：`settings` 表中明文保存（本地单用户应用，文档需注明此限制）；接口响应、日志、错误消息一律不得出现明文。
- 掩码函数 `mask_key(key: str) -> str | None`：`key` 为空 → `None`；`len(key) >= 8` → `key[:3] + "****" + key[-4:]`（例：`sk-proj-1234567890abcd` → `sk-****abcd`）；`len(key) < 8` → `"****"`。
- `GET /api/settings` 与 `PUT /api/settings` 响应中，云端 ASR 与 AI 摘要各返回 `api_key_set: bool` 与 `api_key_masked: str | null`，**不包含 `api_key` 字段**。
- `PUT /api/settings` 请求体中的 `api_key` 语义：字段缺省或 `null` → 保持不变；`""` → 清除已保存的 Key；非空字符串 → 校验（strip 后 1–512 字符、不含控制字符/换行）后覆盖保存。
- 任何日志（包括 uvicorn access log 之外的业务日志）不得打印请求体原文、`api_key`、`Authorization` 头。

### 8.3 `/api/health` 的推导字段

- `ffmpeg`：`{"available": bool, "source": "imageio-ffmpeg"|"none", "version": str|null, "path": str|null}`。
- `engines`：`{"local": EngineStatus+model, "cloud": EngineStatus+base_url/model, "demo": EngineStatus}`（字段见 API.md）。
- `auto_engine`、`demo_mode`：按 §7.3。
- `llm`：`{"configured": bool, "enabled": bool, "summary_mode": "llm"|"rule"}`（`summary_mode` = `llm` 当且仅当 `enabled && configured`，否则 `rule`）。
- `queue`：`{"pending": 排队中任务数, "processing": 处理中任务数(0/1), "max_upload_mb": 当前设置值}`（`pending` 统计 `status='queued'` 的任务数）。
- 健康检查必须**快速且无网络请求**（< 50 ms），不得因云端/本地引擎状态而失败；即使 ffmpeg 缺失也返回 200。

---

## 9. 错误处理与异常策略

### 9.1 统一错误体（所有非 2xx 的 `/api/*` 响应，包括 404 路由不存在、405、422 校验错误、500）

```json
{
  "error": {
    "code": "JOB_NOT_FOUND",
    "message": "任务不存在或已被删除",
    "details": null
  }
}
```

- `code`：大写下划线枚举（见下表）；`message`：中文、面向最终用户、不含堆栈/密钥/文件系统绝对路径；`details`：对象或 `null`（校验错误时为字段级信息数组）。
- 实现：注册 `AppError`、`StarletteHTTPException`、`RequestValidationError`、`Exception` 四类处理器；未捕获异常记录日志（含堆栈，不含请求体）并返回 500 `INTERNAL_ERROR`「服务器内部错误，请稍后重试」。
- 成功响应不带 `error` 字段；`2xx` 均返回 JSON（导出接口除外，返回文件流）。

### 9.2 HTTP 错误码表

| HTTP | code | 触发场景 | message 示例 |
|---|---|---|---|
| 400 | `BAD_REQUEST` | 通用请求错误（如无法解析的表单字段类型） | 请求参数不合法 |
| 400 | `EMPTY_FILE` | 上传文件 0 字节或 content 为空 | 文件为空，无法上传 |
| 400 | `INVALID_EXPORT_FORMAT` | `format` 不在 `txt|srt|md|docx|json` | 不支持的导出格式：pdf（可选：txt、srt、md、docx、json） |
| 404 | `NOT_FOUND` | 未知的 `/api/*` 路径 | 接口不存在 |
| 404 | `JOB_NOT_FOUND` | `{id}` 不存在（详情/删除/重试/改名/导出） | 任务不存在或已被删除 |
| 405 | `METHOD_NOT_ALLOWED` | 方法不允许 | 请求方法不被允许 |
| 409 | `JOB_BUSY` | 对 `processing` 状态的任务执行删除 | 任务正在处理中，暂不能删除，请稍后再试 |
| 409 | `JOB_NOT_RETRYABLE` | 对非 `failed` 任务重试 | 仅失败的任务可以重试 |
| 409 | `JOB_NOT_EDITABLE` | 对非 `completed` 任务改名说话人 | 任务完成后才能修改说话人名称 |
| 409 | `EXPORT_NOT_READY` | 对非 `completed` 任务导出 | 任务尚未完成，暂不能导出 |
| 413 | `FILE_TOO_LARGE` | 文件超过 `max_upload_mb` | 文件超过 200 MB 上限，请压缩或裁剪后重试 |
| 415 | `UNSUPPORTED_FILE_TYPE` | 扩展名不在白名单 | 不支持的文件类型：.txt，请上传 wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等音频文件 |
| 422 | `VALIDATION_ERROR` | 请求体/表单/查询参数校验失败（含非法 `status`/`engine`/`language` 等枚举、类型错误、未知字段；`engine_status` 的 `local.reason` 还可取保留值 `IMPORT_ERROR`） | 请求参数校验失败（`details` 为字段错误列表） |
| 422 | `INVALID_SPEAKER` | 改名请求中的 `speaker_id` 不存在、重复，或名字非法（1–20 字符） | 说话人不存在：spk9 |
| 500 | `INTERNAL_ERROR` | 未捕获异常 | 服务器内部错误，请稍后重试 |
| 503 | `SERVICE_UNAVAILABLE` | 保留（生命周期未就绪时，可选；默认不触发） | 服务暂不可用，请稍后重试 |

> 说明：FastAPI 对缺少必填字段、类型错误、枚举不合法等默认抛 422，统一映射为 `VALIDATION_ERROR`；`details` 为 `[{"field": "status", "reason": "..."}]` 形式（实现可映射 pydantic 的 `loc`/`msg`）。`INVALID_SPEAKER` 使用 422；名字长度等客户端也会预校验。

### 9.3 任务级错误码（`jobs.error_code`，任务 `status=failed` 时写入；不用于 HTTP 响应）

| error_code | 触发场景 | error_message 模板（中文） |
|---|---|---|
| `ENGINE_UNAVAILABLE` | 显式指定的引擎不可用 | `{EngineStatus.message}。{hint}`（hint 为空时只用 message） |
| `FFMPEG_MISSING` | 需要 ffmpeg 解码/转码但不可用 | 未找到可用的 ffmpeg（imageio-ffmpeg 不可用），无法处理该音频格式。请重新安装依赖后重试 |
| `UNSUPPORTED_AUDIO` | 文件损坏/无音频流/时长为 0/转码失败 | 音频文件无法解析，请确认文件完整且为受支持的音频格式 |
| `CLOUD_ASR_ERROR` | 云端 ASR 网络/HTTP/响应错误 | 云端 ASR 调用失败：{原因，不含密钥} |
| `LOCAL_ASR_ERROR` | 本地模型加载或推理异常 | 本地 faster-whisper 转写失败：{简短原因} |
| `TRANSCRIBE_FAILED` | 转写阶段其他未归类异常 | 转写失败：{简短原因} |
| `INTERRUPTED` | 服务重启时任务仍处于 queued/processing | 服务重启导致任务中断，请点击重试 |
| `INTERNAL_ERROR` | 管线其他阶段未预期异常 | 处理过程中发生内部错误，请重试 |

- 摘要失败**不是**任务失败（见 §7.7 回退）。
- 写 `error_message` 前截断到 300 字符，去除换行。

### 9.4 前端错误呈现约定

- 任何 API 非 2xx：读取响应 JSON 的 `error.message`（解析失败则用「请求失败（HTTP {status}）」）；网络错误用「无法连接本地服务，请确认 CallScribe 正在运行」。
- 表单字段级错误：内联显示在对应输入框下方；全局错误：Toast 或页面内联错误条。
- 禁止把 `error.code`/`details`/堆栈直接展示给用户（错误码可在失败详情卡以灰字小字展示）。

---

## 10. 隐私与安全

1. **仅本机访问**：默认绑定 `127.0.0.1`；不启用 CORS 中间件（前端同源）；不提供任何远程遥测/统计/自动更新。
2. **联网最小化**：只有用户显式配置并触发的云端 ASR / LLM 摘要会访问 `base_url`；其它所有功能（健康检查、设置、demo/本地引擎、导出、摘要回退）在断网下可用。
3. **密钥保护**：API Key 只存本地 SQLite、只回传掩码（§8.2）；日志/错误消息/导出文件绝不包含 Key；前端不把 Key 写入 `localStorage`。
4. **文件安全**：上传文件以服务端生成路径保存（`uploads/{job_id}/audio{ext}`），绝不使用客户端文件名拼接路径；扩展名白名单 + 分块大小上限；原始文件名仅作为文本存库/展示；导出附件名经过清洗（§API.md）。
5. **XSS 防护**：前端所有动态内容（文件名、标题、转写文本、摘要、`error.message`、LLM 输出）必须经 `textContent` 或转义函数渲染，禁止 `innerHTML` 拼接（静态 SVG 图标常量除外）。
6. **路径遍历防护**：静态资源由 FastAPI `StaticFiles` 托管（`web/` 目录），不自行拼接路径；导出不读取用户可控路径。
7. **日志**：INFO 级别只记录事件与 job_id（如 `job {id} stage=transcribing`），不记录转写文本、摘要正文、API Key；异常日志保留堆栈但不含请求体。
8. **数据删除**：删除任务同时移除 DB 记录与 `uploads/{job_id}/`、`work/{job_id}/` 文件，不可恢复（UI 需二次确认）。
9. **CSP 友好**：页面不引入内联事件处理器（`onclick=` 等），使用 `addEventListener`；不加载外部脚本。

---

## 11. 演示数据标注清单（`is_demo === true` 时必须出现）

| 位置 | 标注 |
|---|---|
| 顶栏 | 琥珀胶囊「● 演示模式」（当 `health.demo_mode` 为真，即 auto 当前会选 demo）；引擎胶囊「引擎：演示」 |
| 工作台队列项 | 琥珀「演示」徽章（`engine_used === "demo"`） |
| 工作台详情 · 头部 | 琥珀「演示引擎」+「演示」徽章；摘要卡之前整宽提示条：「演示引擎生成内容，非真实语音识别结果」 |
| 工作台详情 · 处理中 | 若 `engine_used === "demo"` 且已进入摘要阶段，同样显示提示条 |
| 导出下拉菜单 | 菜单顶部小字「导出文件将包含演示数据标注」 |
| 历史记录表格 | 引擎列琥珀「演示」徽章 |
| 设置页 · 引擎状态卡 | 演示引擎卡片说明「离线可用；生成演示数据，非真实语音识别结果」 |
| 导出 TXT | 头部行 `引擎：demo（演示引擎，非真实语音识别结果）`，且首段提示「【演示数据】以下内容由演示引擎生成，非真实语音识别结果。」 |
| 导出 SRT | 首条 cue（index 1，`00:00:00,000 --> 00:00:01,000`）文本 `【演示数据】本字幕由演示引擎生成，非真实语音识别结果` |
| 导出 Markdown | 标题后引用块 `> ⚠️ **演示数据**：本文件由演示引擎生成，非真实语音识别结果。` |
| 导出 DOCX | 标题后第 2 段为加粗提示段落「演示数据：本文件由演示引擎生成，非真实语音识别结果。」（颜色 `B8651B`；完整段落顺序见 `docs/API.md` §3.10，2026-12-23 经评审收敛） |
| 导出 JSON | 顶层 `"notice": "本文件由演示引擎生成，非真实语音识别结果"`（非演示任务为 `null`） |

`is_demo === false` 时上述演示标注一律不出现。

---

## 12. 可测试性约定（供 test-writer / verifier）

- **应用工厂**：`from app.main import create_app; app = create_app(tmp_path)`；测试使用 `with TestClient(app) as client:` 以触发 lifespan（启动/停止工作线程）。`tmp_path` 内自动创建 `uploads/`、`work/`、`callscribe.db`，测试间互不污染，不依赖仓库 `data/`。
- **不依赖网络/真实模型**：测试默认设置 `default_engine="auto"` → 解析为 `demo`；静置环境未安装 faster-whisper、未配置云端，测试结果确定。需要验证云端/LLM 时通过 monkeypatch `httpx` 或注入假引擎（实现层应让 `registry.get_engine` 可被 monkeypatch）。
- **不依赖真实语音**：测试音频用 `wave` 模块合成（8 kHz/16 kHz、16-bit PCM，双声道时两声道可写入不同频率/静音），时长 1–10 s；demo 引擎只读 `(duration_ms, channels)`，因此合成文件即可走完整管线。
- **等待终态**：`POST /api/jobs` 返回 202 后，测试轮询 `GET /api/jobs/{id}`（建议 20–50 ms 间隔、上限 5 s）直到 `status in ("completed","failed")`。demo 管线默认无人工延迟，通常 < 300 ms 完成。
- **大文件 413 测试**：先 `PUT /api/settings {"max_upload_mb": 1}`，再上传 > 1 MiB 的 `.wav`。
- **引擎不可用测试**：`PUT /api/settings {"default_engine": "local"}`（环境未装 faster-whisper 时）→ 上传任务 → 终态 `failed`、`error_code="ENGINE_UNAVAILABLE"`；测试应先断言 `health.engines.local.available === false` 作为前置条件（若环境意外安装了 faster-whisper 则跳过该断言分支）。
- **导出校验**：SRT 用正则 `^\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}$` 校验时间行；DOCX 用 `docx.Document(BytesIO(resp.content))` 打开并断言段落含标题/转写内容；JSON `resp.json()` 后校验 `job.segments` 与 `notice`。
- **持久化无关**：每个测试类/函数自建 `create_app(tmp_path)`，不共享 DB。
- **verifier 启动**：`python run.py --port <port> --no-browser`（使用项目 `.venv`），访问 `http://127.0.0.1:<port>/#/workbench`；完成一条 demo 任务后访问 `http://127.0.0.1:<port>/#/workbench/<jobId>` 截图。

---

## 13. 非目标与迭代路线

### 13.1 本期明确不做（禁止顺手实现，避免扩大验收面）

- 用户登录、多租户、权限、计费、云端部署。
- 真实人声分离模型（pyannote 等）；仅双声道分轨 + 单声道单说话人。
- 转写文本在线富文本编辑（仅允许说话人改名）；标题编辑。
- 音频在线播放器、波形图、时间轴点击跳转播放。
- 移动端专属适配（桌面优先，≥980px 可用即可）。
- 自动 push / 部署 / 打包 exe。
- 设置页「测试连接」、异步 Celery/Redis、FTS5 全文索引、国际化（界面仅中文）。

### 13.2 迭代路线（后续版本候选）

| 版本 | 方向 | 要点 |
|---|---|---|
| v0.2 | 体验增强 | 标题/说话人名可编辑并回写导出；分段内关键词高亮；批量导出 zip；历史记录多选删除 |
| v0.3 | 识别质量 | 导入说话人声纹聚类（单声道多人）；自定义热词/术语表；本地模型 GPU 加速检测 |
| v0.4 | 团队与集成 | 可选本地口令保护；飞书/企微 webhook 推送摘要；CSV 汇总导出 |
| v0.5 | 规模化 | SQLite FTS5 全文检索；任务并发度可配置；导入既有通话系统录音目录 |

---

## 14. 设计决策记录（摘要）

| # | 决策 | 理由 | 代价/缓解 |
|---|---|---|---|
| D1 | 一个 `POST /api/jobs` 请求只处理一个文件，批量由前端编排（并发 2） | 接口简单、错误隔离、易测试 | 前端需维护本地上传队列；已在 §3.1.2 固化 |
| D2 | 单工作线程、并发 1 的进程内队列 | 避免 SQLite 写竞争与模型并发内存压力；实现与测试简单 | 吞吐有限；单机个人场景可接受 |
| D3 | 分段与说话人规范化存表，`speaker_name` 读取时联查 | 改名即时、全局一致，无冗余不一致风险 | 详情查询需 2 次查询 + 内存拼装，成本可忽略 |
| D4 | 设置用 KV 表存 JSON 标量，API Key 明文落库仅返回掩码 | 扁平、易扩展；无系统钥匙串依赖 | 本地明文风险；文档与隐私章节明示，仅监听回环 |
| D5 | 显式引擎不可用 → 任务失败而不回退 demo | 避免用户以为在用真实引擎却得到演示数据 | 失败卡片提供原因 + 启用指引 + 重试 |
| D6 | 摘要失败永不导致任务失败，回退规则摘要并标注 `fallback_reason` | 保证任务主产物可用 | 需在 UI 明示回退 |
| D7 | 导出即时生成，不落盘缓存 | 始终反映最新改名与摘要；无需清理 | 每次导出有少量渲染开销（可忽略） |
| D8 | demo 输出仅由 `(duration_ms, channels)` 的 SHA-256 种子决定 | 可复现、跨平台一致、与文件名/时间无关；便于断言 | 不同录音同时长同声道内容相同——演示场景可接受 |
| D9 | 失败时阶段置为 `failed`、保留 `progress` | 状态判断简单（stage 取值集合固定） | 丢失「失败在哪个阶段」细节；由 `error_code` + `stage_message` 部分弥补（可选：不改） |
| D10 | 前端轮询而非 SSE/WebSocket | 无额外依赖、无长连接问题、易调试 | 状态延迟 ≤ 0.8–1.5 s，演示场景无感 |
| D11 | 任务时间戳统一 ISO 8601 UTC（`...Z`），UI 本地化显示 | 存储无歧义，导出可复现 | 前端需做一次本地时区转换 |
| D12 | 不引入 CORS、静态托管与 API 同源 | 减小攻击面，免配置 | 无 |

---

## 15. 回溯清单（实现者自查 / 评审对照）

- [ ] `web/` 断网可完整渲染，无任何外链资源；hash 路由四个路径均可用，`#/workbench/{id}` 可直达。
- [ ] 视觉 token 与 §4.2 色板一致；说话人配色按 role 固定映射；状态徽章四态齐全。
- [ ] 上传：多选/拖拽、客户端预校验、413/415 文案、批量并发 2、上传后跳转首个任务详情。
- [ ] 队列：最近 20 条、进度/阶段/徽章/演示标注、选中态、空态/骨架/错误。
- [ ] 详情：演示提示条在摘要卡之前；摘要来源标签与回退提示；说话人改名 PATCH 并同步分段；导出菜单 5 项；失败卡含重试；处理中 5 步阶段指示器；404 与空态。
- [ ] 历史：统计卡 4 张、搜索防抖 300ms、状态筛选 5 项、分页 10 条、删除确认、重试、空态两种。
- [ ] 设置：引擎状态 3 卡（含启用指引）、4 组表单、API Key 掩码/清除/保持不变语义、dirty 离开确认、保存仅提交变更字段。
- [ ] 后端：`create_app(data_dir)` 工厂、lifespan、遗留任务置 `INTERRUPTED`、统一错误体、分块限额、PRAGMA、索引、demo 台词库与种子算法逐字一致、规则/LLM 摘要与回退、五种导出（含演示标注与 Content-Disposition）。
- [ ] `GET /api/health` 结构完整、无网络请求、ffmpeg 缺失仍 200。
