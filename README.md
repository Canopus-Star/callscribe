# CallScribe · 通话录音转写工作台

把「通话录音文件」变成一份**可读、可检索、可导出**的通话记录：上传录音 → 自动按声道区分坐席与客户 → 生成带时间戳的转写文本、摘要、关键要点与待办事项 → 历史检索 → 导出 TXT / SRT / Markdown / Word / JSON。

- 本地 Web 应用：本机启动一个 FastAPI 服务，浏览器打开即可用；录音文件默认只留在本机（`data/` 目录）
- 纯本地优先：转写引擎可插拔——本地离线 `faster-whisper`、OpenAI 兼容云端 ASR、离线演示引擎（demo）
- 零前端构建：`web/` 下是原生 HTML/CSS/ES Module，无 CDN、无外链资源、无打包步骤

> **诚信提示**：未安装本地模型且未配置云端 ASR 时，`auto` 会回退到 **demo 演示引擎**。演示引擎不识别真实语音，只按音频时长与声道数生成确定性的中文客服通话示例文本，仅用于离线演示、界面验收与自动化测试；页面与导出文件都会显著标注「演示数据，非真实语音识别结果」。要转写真实录音，请按[转写引擎](#转写引擎)配置本地或云端引擎。

---

## 功能特性

| 能力 | 说明 |
|---|---|
| 批量转写队列 | 拖拽 / 多选上传（wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等），逐文件入队、实时进度与阶段显示、失败重试、删除 |
| 双声道说话人区分 | 常见通话录音为「左声道坐席 / 右声道客户」（声道 0 = 坐席、声道 1 = 客户）：分轨转写后按时间轴合并；单声道录音按「说话人 1」处理 |
| 三引擎可插拔 | `demo` 离线演示 / `local` 本地 faster-whisper / `cloud` OpenAI 兼容 ASR；`auto` 按「本地就绪 → 云端已配置 → demo」顺序解析 |
| 通话摘要与要点 | 规则版摘要（确定性：摘要句、关键要点、待办句、关键词）开箱即用；配置大模型后自动切到 AI 摘要，调用失败自动回退规则版且不影响任务完成 |
| 历史记录与检索 | 列表分页、关键词搜索（标题 / 文件名 / 转写全文）、状态筛选、统计卡片、回看详情 |
| 说话人改名 | 在转写详情里直接改说话人显示名（如「坐席」→「客服小李」），详情、历史与所有导出即时生效 |
| 多格式导出 | TXT、SRT 字幕、Markdown 纪要、Word(.docx)、JSON 结构化数据；全部带统一元信息与说话人名称 |
| 隐私与安全 | 默认仅监听 `127.0.0.1`、不启用 CORS、无遥测；API Key 只存本地且接口只回传掩码；前端动态内容全走 `textContent`，无 `innerHTML` 拼接 |

## 界面预览

| 工作台 · 任务详情 | 历史记录 | 设置 |
|---|---|---|
| ![工作台](docs/screenshots/workbench.png) | ![历史记录](docs/screenshots/history.png) | ![设置](docs/screenshots/settings.png) |

更多截图：[导出菜单](docs/screenshots/workbench-export-menu.png)（含「导出文件将包含演示数据标注」提示）、[设置页 422 字段级内联错误](docs/screenshots/settings-422.png)。

## 快速开始（Windows）

环境要求：Windows 10/11 + Python 3.10 及以上（本项目在 Python 3.13 上开发验证），无需系统安装 ffmpeg（`imageio-ffmpeg` 自带二进制）。

### 方式一：一键启动（推荐）

双击项目根目录的 **`start.bat`**。脚本会自动：

1. 没有 `.venv` 时创建虚拟环境；
2. 缺少依赖时安装 `requirements.txt`（默认源失败会自动切换清华 / 阿里云镜像重试）；
3. 启动服务并打开浏览器访问 <http://127.0.0.1:8765>。

### 方式二：手动启动

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe run.py
```

常用参数：

```powershell
.venv\Scripts\python.exe run.py --port 8788          # 指定端口（默认 8765）
.venv\Scripts\python.exe run.py --no-browser         # 不自动打开浏览器
.venv\Scripts\python.exe run.py --host 0.0.0.0       # 允许局域网访问（默认仅本机 127.0.0.1）
```

### 先生成一段样例音频试试

仓库不带真实通话录音，可以用标准库脚本合成一段测试用 WAV（仅正弦波与包络，**不含真实人声**）：

```powershell
.venv\Scripts\python.exe scripts\make_sample_call.py --out sample_dual_6s.wav --duration 6 --mode dual
.venv\Scripts\python.exe scripts\make_sample_call.py --out sample_mono_5s.wav --duration 5 --mode mono
```

在工作台把 `sample_dual_6s.wav` 拖进去：任务会以 demo 引擎完成，展示「坐席 / 客户」交替的通话转写、规则摘要、要点、待办与关键词（带琥珀色「演示」标注）。换成真实录音并启用真实引擎后，同样的流程会得到真实转写结果。

### 启动失败排查（Windows）

`start.bat` 会自动查找可用的 Python 3.10+：依次尝试 `py` 启动器、`python` / `python3`、`%LOCALAPPDATA%\Programs\Python\Python3*`、`C:\Program Files\Python3*`、`C:\Python3*` 以及 conda / miniconda，并自动跳过 Microsoft Store 的空壳别名；都不存在时会给出中文指引，并询问是否用 winget 自动安装 Python 3.12。

- **提示「未找到可用的 Python」或「创建虚拟环境失败」**：说明本机没有可用的 Python 3.10+。任选其一：
  1. 从 <https://www.python.org/downloads/windows/> 安装 Python 3.12 / 3.13，安装界面勾选 **Add python.exe to PATH**，装完重新双击 `start.bat`；
  2. 在命令提示符执行 `winget install -e --id Python.Python.3.12`，装完重新双击 `start.bat`；
  3. 已安装但不在 PATH：设置环境变量 `CALLSCRIBE_PYTHON` 指向 `python.exe` 完整路径（如 `set CALLSCRIBE_PYTHON=C:\Python312\python.exe`）后重试。
- **提示「当前目录不是完整的 CallScribe 程序目录」**：说明只是把 `start.bat` 单独复制到了桌面或别的文件夹。`start.bat` 依赖同目录的 `requirements.txt`、`app/`、`web/` 等文件，请双击**项目文件夹里**的 `start.bat`，或在桌面创建指向它的快捷方式（不要单独拷贝 bat）。
- **依赖安装失败**：`start.bat` 会按 默认源 → 清华镜像 → 阿里云镜像 依次重试；仍失败请检查网络或代理，或手动执行：
  `.venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt`
- **端口被占用**：`.venv\Scripts\python.exe run.py --port 8788`。
- `start.bat` 采用 GBK（cp936）编码 + CRLF 换行，以适配中文 Windows 的 cmd.exe 解析（避免 UTF-8 批处理在长流程下的解析偏移问题）；修改时请保持该编码。

## 转写引擎

| 引擎 | 说明 | 何时使用 |
|---|---|---|
| `demo` | 离线演示引擎。不读取音频内容，只由 `(时长, 声道数)` 确定性生成中文客服示例对话（`sha256` 种子 + 固定台词库）；双声道分轨为坐席/客户，单声道为单说话人 | 未安装本地模型且未配置云端时自动回退；UI 验收、离线演示、自动化测试 |
| `local` | 本地离线 `faster-whisper`（CTranslate2）推理，录音不出本机；未安装或模型缺失时状态为「不可用」并给出启用指引 | 追求隐私、愿意本机算力与首次下载模型 |
| `cloud` | OpenAI 兼容 `POST {base_url}/audio/transcriptions`（`response_format=verbose_json`，读取 segments；也兼容纯 text 返回） | 本机性能有限、想要更好的识别效果 |

**`auto` 解析优先级**：`local` 可用（包已安装且模型目录存在 `model.bin`）→ 使用 `local`；否则 `cloud` 已配置（`base_url` + `api_key` + `model` 齐全）→ 使用 `cloud`；否则使用 `demo`。每次任务创建时解析并记录 `engine_requested` / `engine_used`，界面与导出均以实际使用的引擎为准。可在设置页或上传前选择本次引擎（`auto/local/cloud/demo`）；显式指定不可用的引擎时任务会失败并提示原因（不会悄悄回退到 demo）。

### 启用本地离线引擎 faster-whisper（可选）

```powershell
# 1) 安装依赖（ctranslate2 固定 4.6.0，原因见 requirements-asr.txt 注释）
.venv\Scripts\python.exe -m pip install -r requirements-asr.txt
# 2) 下载模型到 data/models/<模型名>/
.venv\Scripts\python.exe -m app.engines.local_whisper --download-model small
```

- 可用模型：`tiny / base / small / medium / large-v3`；默认 `small`，在 4 核 CPU 上约 **1.2 倍实时**（20 秒音频约 16 秒出结果），5 分钟通话大约 4–5 分钟；`medium` 更准但慢约 3–5 倍，`large-v3` 需要更强的机器。
- 模型下载走 HuggingFace；国内网络可先 `set HF_ENDPOINT=https://hf-mirror.com` 再下载，或直接从 ModelScope 手动下载 `Systran/faster-whisper-small` 的 `model.bin / config.json / tokenizer.json / vocabulary.txt` 放进 `data/models/small/`。
- 也可以用环境变量 `CALLSCRIBE_WHISPER_MODEL_DIR` 指向已有的 CTranslate2 模型目录；模型在设置页「本地模型」中选择。
- 音频解码由应用自己完成（`wave` → ffmpeg → PyAV 回退），不依赖 PyAV 版本；VAD 依赖 onnxruntime，会在子进程里探测，导入失败或崩溃时**自动关闭 VAD**（可用 `CALLSCRIBE_WHISPER_VAD=0/1` 强制）。
- 语言选 `zh` 时附带简体中文提示以减少繁体输出，可用 `CALLSCRIBE_WHISPER_INITIAL_PROMPT` 覆盖（设为空串即关闭）。
- 安装完成后重启服务，设置页与 `/api/health` 中 `engines.local.available` 会变为 `true`，`auto` 即优先走本地；任务详情不再出现琥珀色「演示」标记。
- 精度提示：电话录音常见 8 kHz 且带背景噪声，`small` 可用但不完美；单声道双人通话无法区分说话人（统一为「说话人 1」）。对准确率要求高时，建议在设置里配置云端 ASR，或换 `medium` 模型。

> 版本注意：`ctranslate2` 4.9.x 在部分 Windows 机器上加载模型即触发原生崩溃（会连带终止服务进程），因此 `requirements-asr.txt` 固定为 4.6.0；升级前请先在目标机器上单独验证。

### 配置云端 ASR（可选）

在「设置 → 云端 ASR」填写：`base_url`（如 `https://api.openai.com/v1`）、`model`（如 `whisper-1` 或你使用的兼容服务模型名）、`api_key`，保存即可。接口 Key 保存后只回显掩码（如 `sk-****abcd`），不会以明文出现在接口响应、错误消息或导出文件中。

### AI 摘要（可选）

在「设置 → AI 摘要」开启并填写 OpenAI 兼容的 `base_url`、`model`、`api_key`。转写完成后会调用 `/chat/completions` 生成：摘要、关键要点、待办事项、关键词（要求 JSON 输出并做字段校验与截断）。未开启、未配置、超时、返回内容不合法时，都会自动回退到规则版摘要（`summary.source = rule`），任务仍正常完成。

## 使用说明

- **工作台**：顶部是上传区（可先选本次引擎 / 语言，默认跟随设置），左侧是任务队列（排队 / 处理中 / 已完成 / 失败，失败项显示原因并可重试），右侧是选中任务的详情：标题与元信息、演示提示条（仅演示数据）、摘要卡（摘要 / 要点 / 待办 / 关键词）、说话人条（可点击改名）、按时间轴排列的转写分段、导出下拉菜单。地址栏 `#/workbench/<任务ID>` 可直接深链到某个任务。
- **历史记录**：统计卡（完成任务、总时长、演示任务数等）、搜索框（标题 / 文件名 / 转写文本）、状态筛选与分页；行内可进入详情、重试失败任务、删除任务（二次确认，同时删除上传文件与中间产物）。
- **设置**：三引擎状态卡（可用性与原因 / 启用指引）、默认引擎、识别语言、本地模型、云端 ASR、AI 摘要、上传大小上限。`api_key` 输入框留空表示保持原值，点击「清除」会提交空字符串以删除已保存的 Key。

### 导出格式

| 格式 | 内容要点 |
|---|---|
| `txt` | 头部元信息（标题、来源文件、时长、引擎、导出时间）+ 摘要 + 带时间戳与说话人的全文；演示任务带演示声明 |
| `srt` | 标准字幕（`HH:MM:SS,mmm --> HH:MM:SS,mmm`），每段一条 cue，`说话人名：文本`；演示任务首条 cue 为演示声明 |
| `md` | Markdown 纪要：标题、元信息、摘要 / 要点 / 待办 / 关键词、转写全文；演示任务带引用块声明 |
| `docx` | Word 文档：标题、演示提示段（演示任务）、元信息、摘要各节、转写全文（带样式与说话人区分） |
| `json` | 结构化数据：`job`、`speakers`、`segments`、`summary`、`notice`（演示任务为「本文件由演示引擎生成，非真实语音识别结果」，否则 `null`） |

导出接口：`GET /api/jobs/{id}/export?format=txt|srt|md|docx|json`（仅 `completed` 任务可导出，否则返回 `409 EXPORT_NOT_READY`）。

## 数据与隐私

- 数据目录默认为项目根 `data/`（可用环境变量 `CALLSCRIBE_DATA_DIR` 覆盖）：
  - `callscribe.db`：SQLite（任务、说话人、分段、设置）
  - `uploads/{job_id}/audio.{ext}`：上传的原始音频（文件名由服务端生成，不使用客户端文件名拼接路径）
  - `work/{job_id}/`：处理中间产物（转码 WAV），任务结束即清理
  - `models/<name>/`：本地 faster-whisper 模型（可选）
- 服务默认只绑定 `127.0.0.1`、无 CORS、无遥测、无自动更新；除你主动配置并触发的云端 ASR / AI 摘要外，不访问网络。
- API Key 以明文存放在本机 `settings` 表中（单用户本地应用的取舍），任何 HTTP 响应、错误消息与导出文件都只出现掩码；日志不记录请求体、转写正文与密钥。
- 删除任务会同时删除数据库记录、上传文件与中间产物，不可恢复（界面上有二次确认）。

## 项目结构

```text
run.py                      # 启动入口：--host / --port / --no-browser
start.bat                   # Windows 一键启动（建 venv、装依赖、启动）
requirements.txt            # 运行时依赖
requirements-dev.txt        # + pytest
requirements-asr.txt        # 可选：faster-whisper
app/
  main.py                   # create_app(data_dir=None) 工厂 + app；lifespan 启停队列线程
  config.py  db.py  errors.py  schemas.py
  api/                      # health / settings / jobs / stats
  services/                 # pipeline / audio / queue / job_service / settings_service / summarizer / exporter
  engines/                  # base / registry / demo / local_whisper / cloud_asr
web/
  index.html
  static/css/app.css
  static/js/                # app / api / router / dom / ui / format / icons + views/{workbench,history,settings}
docs/
  DESIGN.md                 # 产品与技术设计（信息架构、视觉规范、管线、数据模型、安全、验收）
  API.md                    # REST 契约（11 个端点、字段、错误码、导出格式）
  screenshots/              # 界面截图
scripts/make_sample_call.py # 合成测试用 WAV（标准库）
tests/                      # pytest 回归测试（194 个用例，Demo 引擎 + 临时数据目录，离线可跑）
```

## 开发与测试

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest tests -q
```

测试不依赖网络、真实语音模型或真实 API Key：用 `TestClient(create_app(tmp_path))` 驱动完整管线，云端 ASR 与 LLM 用本地 stub（`httpx.MockTransport` / 假引擎）验证成功、失败与回退路径；详细覆盖矩阵与已知未覆盖项见 `.agent-runs/2026-12-23/task-001/test-report.md`（本地过程记录，不入库）。

## 已知限制

- **本地 ASR 已在 Windows（Python 3.13 / 4 核 CPU）上用 `small` 模型实测通过**（`ctranslate2` 固定 4.6.0；音频由应用自行解码；onnxruntime 不可用时自动关闭 VAD）；`medium` / `large-v3` 与 GPU 加速未验证。真实云端 ASR / LLM 仍只通过本地 stub 验证请求形状与回退逻辑，未用真实 Key 联网验证。
- **单声道录音不做声纹分离**：单声道通话会归为单一说话人「说话人 1」；只有双声道录音才会按声道区分坐席/客户。
- **处理队列为单工作线程**：任务按 FIFO 串行处理（本地单用户场景足够；并发度可后续做成配置项）。
- **演示引擎不是语音识别**：demo 输出内容与录音实际内容无关，仅用于演示与验收；任何正式使用都必须配置 local 或 cloud 引擎。
- **单机单用户**：无登录、无鉴权，默认仅监听 `127.0.0.1`；如需局域网访问（`--host 0.0.0.0`）请自行评估网络环境。
- **不做音频在线播放**、转写正文在线编辑、移动端专属适配。
- 未做打包 exe / 安装包；依赖 Python 环境（`start.bat` 已封装）。

## 后续路线（候选）

- v0.2：标题编辑、历史批量多选、批量导出 zip、分段内关键词高亮
- v0.3：单声道声纹聚类区分说话人、自定义热词/术语表、本地模型 GPU 检测
- v0.4：本地口令保护、摘要 webhook 推送、CSV 汇总导出
- v0.5：SQLite FTS5 全文检索、队列并发度配置、监控既有通话录音目录

## 设计文档

- [`docs/DESIGN.md`](docs/DESIGN.md)：产品定位、信息架构、三个页面的布局与交互、视觉规范（色板/字阶/组件）、系统架构、转写管线、引擎抽象与 demo 算法、摘要算法、SQLite 数据模型、错误体系、隐私安全、演示标注清单、非目标与路线
- [`docs/API.md`](docs/API.md)：全部 11 个端点的请求/响应示例、字段说明、状态机、错误码、导出格式与前端调用速查
