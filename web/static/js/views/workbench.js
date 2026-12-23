// 工作台视图：上传卡片 + 任务队列（左列）与任务详情（右列）。
// 路由 #/workbench（未选任务）与 #/workbench/{jobId}（详情）共用同一视图实例，
// 切换任务时只更新详情区，不中断队列轮询与批量上传。

import { el, clear } from '../dom.js';
import { iconElement } from '../icons.js';
import * as fmt from '../format.js';
import * as ui from '../ui.js';
import { ApiError, errorText, UPLOAD_NETWORK_ERROR_MESSAGE } from '../api.js';

const ALLOWED_EXT = ['.wav', '.mp3', '.m4a', '.amr', '.aac', '.flac', '.ogg', '.opus', '.wma', '.mp4', '.webm'];
const UPLOAD_CONCURRENCY = 2;
const QUEUE_SIZE = 20;
const QUEUE_POLL_MS = 1500;
const DETAIL_POLL_MS = 800;
const POLL_FAIL_LIMIT = 3;

const STEPS = [
  { key: 'probing', label: '解析音频' },
  { key: 'extracting', label: '转码预处理' },
  { key: 'transcribing', label: '语音转写' },
  { key: 'merging', label: '合并分段' },
  { key: 'summarizing', label: '生成摘要' }
];

const EXPORT_FORMATS = [
  { fmt: 'txt', label: 'TXT 纯文本', ext: '.txt', icon: 'file-text' },
  { fmt: 'srt', label: 'SRT 字幕', ext: '.srt', icon: 'captions' },
  { fmt: 'md', label: 'Markdown 纪要', ext: '.md', icon: 'file-text' },
  { fmt: 'docx', label: 'Word 文档', ext: '.docx', icon: 'file-doc' },
  { fmt: 'json', label: 'JSON 数据', ext: '.json', icon: 'braces' }
];

const ENGINE_HINT_CODES = ['ENGINE_UNAVAILABLE', 'LOCAL_ASR_ERROR', 'CLOUD_ASR_ERROR'];

export function mount(root, ctx, initialRoute) {
  const state = {
    destroyed: false,
    jobId: undefined, // undefined = 尚未同步；null = #/workbench；string = 详情
    queue: { items: [], total: 0, loaded: false, loading: false, error: null },
    queueFailCount: 0,
    queuePollTimer: null,
    uploads: [],
    uploadSeq: 0,
    exportOpen: false,
    detail: {
      job: null,
      json: '',
      loading: false,
      error: null,
      notFound: false,
      failCount: 0,
      pollTimer: null,
      inlineError: null,
      editing: null,
      retrying: false
    }
  };

  // ---------------------------------------------------------------------------
  // 页面骨架
  // ---------------------------------------------------------------------------
  const headHint = el('div', { class: 'wb-head-hint' });
  const pageHead = el(
    'div',
    { class: 'page-head' },
    el(
      'div',
      { class: 'page-head-left' },
      el('h1', { class: 'page-title' }, '工作台'),
      el('p', { class: 'page-sub' }, '上传通话录音，自动完成转写、说话人区分与摘要')
    ),
    headHint
  );

  // 上传卡片 ---------------------------------------------------------------
  const dzMain = el('div', { class: 'dz-main' }, '拖拽录音文件到这里，或点击选择');
  const dzLimit = el('div', { class: 'dz-limit' }, `单个文件不超过 ${ctx.getMaxUploadMb()} MB`);
  const fileInput = el('input', {
    type: 'file',
    class: 'file-input-hidden',
    multiple: true,
    tabindex: '-1',
    'aria-hidden': 'true',
    accept: '.wav,.mp3,.m4a,.amr,.aac,.flac,.ogg,.opus,.wma,.mp4,.webm,audio/*'
  });
  const dropzone = el(
    'div',
    { class: 'dropzone', role: 'button', tabindex: '0', 'aria-label': '上传录音文件' },
    el('div', { class: 'dz-icon' }, iconElement('upload', 20)),
    dzMain,
    el('div', { class: 'dz-sub' }, '支持 wav、mp3、m4a、amr、aac、flac、ogg、opus、wma 等格式，可一次选择多个文件'),
    dzLimit
  );
  const engineSel = makeSelect(
    [
      ['', '跟随设置'],
      ['auto', '自动'],
      ['local', '本地 faster-whisper'],
      ['cloud', '云端 ASR'],
      ['demo', '演示引擎']
    ],
    '本次转写引擎'
  );
  const langSel = makeSelect(
    [
      ['', '跟随设置'],
      ['auto', '自动检测'],
      ['zh', '中文'],
      ['en', '英语'],
      ['ja', '日语'],
      ['ko', '韩语'],
      ['yue', '粤语']
    ],
    '本次识别语言'
  );
  const uploadOpts = el(
    'div',
    { class: 'upload-opts' },
    el('label', { class: 'opt' }, el('span', { class: 'opt-label' }, '本次引擎'), wrapSelect(engineSel)),
    el('label', { class: 'opt' }, el('span', { class: 'opt-label' }, '本次语言'), wrapSelect(langSel))
  );
  const uploadCard = el('section', { class: 'card upload-card', 'aria-label': '上传录音' }, dropzone, fileInput, uploadOpts);

  // 队列卡片 ---------------------------------------------------------------
  const qCount = el('span', { class: 'count-badge' }, '–');
  const qRefreshBtn = el(
    'button',
    { class: 'btn-icon', type: 'button', title: '刷新队列', 'aria-label': '刷新队列' },
    iconElement('refresh', 16)
  );
  const qErrorSlot = el('div', { class: 'queue-error-slot' });
  const qList = el('div', { class: 'queue-list' });
  const queueCard = el(
    'section',
    { class: 'card queue-card', 'aria-label': '任务队列' },
    el(
      'div',
      { class: 'card-head' },
      el('div', { class: 'card-head-left' }, el('h2', { class: 'card-title' }, '任务队列'), qCount),
      qRefreshBtn
    ),
    qErrorSlot,
    qList,
    el('a', { class: 'queue-more', href: '#/history' }, '查看全部历史记录 →')
  );

  // 详情卡片 ---------------------------------------------------------------
  const detailCard = el('section', { class: 'card detail-card', 'aria-label': '任务详情' });

  const grid = el(
    'div',
    { class: 'wb-grid' },
    el('div', { class: 'wb-left' }, uploadCard, queueCard),
    el('div', { class: 'wb-right' }, detailCard)
  );
  const page = el('div', { class: 'wb-page' }, pageHead, grid);
  root.append(page);

  // ---------------------------------------------------------------------------
  // 顶栏提示 / 上传限制
  // ---------------------------------------------------------------------------
  function updateHeadHint() {
    clear(headHint);
    if (ctx.state.health && !ctx.state.healthError) {
      const label = fmt.ENGINE_PILL[ctx.state.health.auto_engine] || ctx.state.health.auto_engine || '—';
      headHint.append(el('span', { class: 'head-hint-text' }, `auto 当前解析引擎：${label}`));
    } else if (ctx.state.healthError) {
      headHint.append(el('span', { class: 'head-hint-warn' }, '本地服务未连接'));
    }
    headHint.append(el('a', { class: 'link-btn', href: '#/settings' }, '引擎与设置 →'));
  }

  function refreshUploadLimit() {
    dzLimit.textContent = `单个文件不超过 ${ctx.getMaxUploadMb()} MB`;
  }

  // ---------------------------------------------------------------------------
  // 上传：预校验 → 并发 2 上传 → 202 JobDetail
  // ---------------------------------------------------------------------------
  function enqueueFiles(files) {
    const maxMb = ctx.getMaxUploadMb();
    for (const file of files) {
      if (!file) continue;
      const localId = ++state.uploadSeq;
      const name = file.name || '未命名文件';
      const dot = name.lastIndexOf('.');
      const ext = dot > 0 ? name.slice(dot).toLowerCase() : '';
      let precheckError = null;
      if (!ALLOWED_EXT.includes(ext)) {
        precheckError = `不支持的文件类型：${ext || '（无扩展名）'}，请上传 wav/mp3/m4a/amr/aac/flac/ogg/opus/wma 等音频文件`;
      } else if (file.size === 0) {
        precheckError = '文件为空，无法上传';
      } else if (file.size > maxMb * 1024 * 1024) {
        precheckError = `文件超过 ${maxMb} MB 上限`;
      }
      state.uploads.push({
        localId,
        file,
        name,
        size: typeof file.size === 'number' ? file.size : 0,
        state: precheckError ? 'failed' : 'pending',
        precheck: Boolean(precheckError),
        progress: 0,
        indeterminate: !precheckError,
        error: precheckError,
        _els: null
      });
    }
    renderQueueList();
    pump();
  }

  function readUploadOptions() {
    const opts = {};
    if (engineSel.value) opts.engine = engineSel.value;
    if (langSel.value) opts.language = langSel.value;
    return opts;
  }

  function pump() {
    if (state.destroyed) return;
    let slots = UPLOAD_CONCURRENCY - state.uploads.filter((u) => u.state === 'uploading').length;
    for (const entry of state.uploads) {
      if (slots <= 0) break;
      if (entry.state === 'pending') {
        slots -= 1;
        startUpload(entry);
      }
    }
  }

  async function startUpload(entry) {
    entry.state = 'uploading';
    entry.progress = 0;
    entry.indeterminate = true;
    entry.error = null;
    renderQueueList();
    const opts = readUploadOptions();
    try {
      const job = await ctx.api.createJob(entry.file, opts, {
        onProgress: (loaded, total) => {
          if (state.destroyed || entry.state !== 'uploading') return;
          if (total > 0) {
            entry.indeterminate = false;
            entry.progress = Math.min(99, Math.round((loaded / total) * 100));
            updateUploadProgressRow(entry);
          }
        }
      });
      if (state.destroyed) return;
      state.uploads = state.uploads.filter((u) => u.localId !== entry.localId);
      const q = state.queue;
      q.items = [job, ...q.items.filter((j) => j.id !== job.id)].slice(0, QUEUE_SIZE);
      q.total += 1;
      q.loaded = true;
      renderQueueList();
      renderQueueHead();
      scheduleQueuePoll();
      if (location.hash === '#/workbench' || location.hash === '' || location.hash === '#/') {
        location.hash = `#/workbench/${job.id}`;
      }
    } catch (err) {
      if (state.destroyed) return;
      entry.state = 'failed';
      entry.indeterminate = false;
      if (err instanceof ApiError && err.code === 'NETWORK') entry.error = UPLOAD_NETWORK_ERROR_MESSAGE;
      else if (err instanceof ApiError) entry.error = err.message;
      else entry.error = '上传失败，请稍后重试';
      renderQueueList();
    }
    pump();
  }

  function updateUploadProgressRow(entry) {
    const row = entry._els;
    if (!row) return;
    row.bar.classList.toggle('is-indeterminate', entry.indeterminate);
    const fill = row.bar.querySelector('.progress-fill');
    if (fill && !entry.indeterminate) fill.style.width = `${entry.progress}%`;
    row.bar.setAttribute('aria-valuenow', String(entry.progress));
    row.pct.textContent = entry.indeterminate ? '…' : `${entry.progress}%`;
  }

  function removeUpload(localId) {
    state.uploads = state.uploads.filter((u) => u.localId !== localId);
    renderQueueList();
  }

  function buildUploadRow(u) {
    const failed = u.state === 'failed';
    const row = el('div', { class: `queue-item is-local${failed ? ' is-failed' : ''}` });
    const badge = failed
      ? el('span', { class: 'badge badge-failed' }, el('span', { class: 'badge-dot', 'aria-hidden': 'true' }), el('span', null, u.precheck ? '无法上传' : '上传失败'))
      : el('span', { class: 'badge badge-brand' }, iconElement('loader', 12), el('span', null, '上传中…'));
    row.append(
      el(
        'div',
        { class: 'q-row1' },
        iconElement('file-audio', 16, 'q-file-icon'),
        el('span', { class: 'q-title', title: u.name }, u.name),
        el('span', { class: 'q-badges' }, badge)
      ),
      el('div', { class: 'q-meta' }, fmt.formatBytes(u.size))
    );
    if (failed) {
      const rm = el('button', { class: 'link-btn link-danger', type: 'button' }, '移除');
      rm.addEventListener('click', () => removeUpload(u.localId));
      row.append(el('div', { class: 'q-fail-line' }, el('span', { class: 'q-fail-msg' }, u.error || '上传失败'), rm));
      u._els = null;
    } else {
      const bar = ui.progressBar({ value: u.progress, indeterminate: u.indeterminate });
      const pct = el('span', { class: 'q-pct' }, u.indeterminate ? '…' : `${u.progress}%`);
      row.append(el('div', { class: 'q-row3' }, el('div', { class: 'q-progress-line' }, bar, pct)));
      u._els = { bar, pct };
    }
    return row;
  }

  // ---------------------------------------------------------------------------
  // 队列（最近 20 条服务端任务 + 本地上传项）
  // ---------------------------------------------------------------------------
  function clearQueuePollTimer() {
    if (state.queuePollTimer) {
      clearTimeout(state.queuePollTimer);
      state.queuePollTimer = null;
    }
  }

  function shouldPollQueue() {
    return state.queue.items.some((j) => j.status === 'queued' || j.status === 'processing');
  }

  function scheduleQueuePoll() {
    clearQueuePollTimer();
    if (state.destroyed) return;
    if (state.queueFailCount >= POLL_FAIL_LIMIT) return;
    if (!shouldPollQueue()) return;
    const delay = QUEUE_POLL_MS * (document.hidden ? 3 : 1);
    state.queuePollTimer = setTimeout(() => {
      state.queuePollTimer = null;
      if (!state.destroyed) loadQueue(false);
    }, delay);
  }

  async function loadQueue(manual) {
    if (state.queue.loading) return;
    clearQueuePollTimer();
    state.queue.loading = true;
    renderQueueHead();
    if (!state.queue.loaded) renderQueueList();
    let ok = false;
    try {
      const data = await ctx.api.listJobs({ page: 1, pageSize: QUEUE_SIZE });
      if (state.destroyed) return;
      state.queue.items = Array.isArray(data && data.items) ? data.items : [];
      state.queue.total = Number(data && data.total) || 0;
      state.queue.loaded = true;
      state.queue.error = null;
      state.queueFailCount = 0;
      ok = true;
    } catch (err) {
      if (state.destroyed) return;
      state.queueFailCount += 1;
      if (!state.queue.loaded || manual || state.queueFailCount >= POLL_FAIL_LIMIT) {
        state.queue.error = errorText(err);
      }
    } finally {
      if (!state.destroyed) {
        state.queue.loading = false;
        state.queue.loaded = ok || state.queue.loaded;
        renderQueueHead();
        renderQueueList();
        scheduleQueuePoll();
      }
    }
  }

  function renderQueueHead() {
    qCount.textContent = state.queue.loaded ? String(state.queue.total) : '–';
    qCount.classList.toggle('is-hidden', !state.queue.loaded && !state.queue.error);
    qRefreshBtn.classList.toggle('is-spinning', state.queue.loading);
    qRefreshBtn.disabled = state.queue.loading;
  }

  function buildJobRow(job) {
    const selected = state.jobId === job.id;
    const row = el('a', {
      class: `queue-item${selected ? ' is-selected' : ''}`,
      href: `#/workbench/${job.id}`,
      'data-job-id': job.id,
      'aria-current': selected ? 'true' : null
    });
    const badges = el('span', { class: 'q-badges' });
    if (job.engine_used === 'demo') badges.append(ui.demoBadge());
    badges.append(ui.statusBadge(job.status));
    row.append(
      el(
        'div',
        { class: 'q-row1' },
        iconElement('file-audio', 16, 'q-file-icon'),
        el('span', { class: 'q-title', title: job.title || '' }, job.title || '未命名通话'),
        badges
      )
    );

    const meta = [fmt.formatDurationMs(job.duration_ms)];
    if (job.channels !== null && job.channels !== undefined) meta.push(`${job.channels} 声道`);
    meta.push(fmt.formatBytes(job.file_size));
    meta.push(fmt.formatShortDateTime(job.created_at));
    row.append(el('div', { class: 'q-meta' }, meta.join(' · ')));

    if (job.status === 'queued' || job.status === 'processing') {
      const pct = fmt.clampPct(job.progress);
      const bar = ui.progressBar({
        value: job.status === 'queued' ? 0 : pct,
        demo: job.engine_used === 'demo',
        queued: job.status === 'queued'
      });
      row.append(
        el(
          'div',
          { class: 'q-row3' },
          el('div', { class: 'q-progress-line' }, bar, el('span', { class: 'q-pct' }, `${pct}%`)),
          el(
            'div',
            { class: 'q-stage', title: job.stage_message || '' },
            job.stage_message || (job.status === 'queued' ? '排队等待中' : '正在处理')
          )
        )
      );
    } else if (job.status === 'completed') {
      const parts = [`${job.segment_count || 0} 段`];
      if (job.summary_source) parts.push(`摘要：${fmt.summarySourceLabel(job.summary_source)}`);
      row.append(el('div', { class: 'q-note' }, parts.join(' · ')));
    } else if (job.status === 'failed') {
      const short = fmt.failedShortLabel(job.error_code);
      row.append(el('div', { class: 'q-note q-note-fail', title: job.error_code ? `错误码：${job.error_code}` : null }, short));
    }
    return row;
  }

  function renderQueueList() {
    clear(qList);
    clear(qErrorSlot);
    if (state.queue.error) {
      qErrorSlot.append(
        ui.inlineErrorBar(`队列加载失败：${state.queue.error}`, () => {
          state.queueFailCount = 0;
          loadQueue(true);
        })
      );
    }
    if (state.queue.loading && !state.queue.loaded) {
      for (let i = 0; i < 3; i += 1) qList.append(el('div', { class: 'skeleton q-skel', 'aria-hidden': 'true' }));
      return;
    }
    if (!state.queue.loaded && state.queue.error) return;

    let shown = 0;
    for (const u of state.uploads) {
      qList.append(buildUploadRow(u));
      shown += 1;
    }
    for (const job of state.queue.items) {
      if (shown >= QUEUE_SIZE) break;
      qList.append(buildJobRow(job));
      shown += 1;
    }
    if (shown === 0 && state.queue.loaded) {
      qList.append(
        el(
          'div',
          { class: 'queue-empty' },
          el('div', { class: 'queue-empty-title' }, '还没有任务'),
          el('p', { class: 'queue-empty-desc' }, '上传录音后，任务会在这里显示实时进度。')
        )
      );
    }
  }

  // ---------------------------------------------------------------------------
  // 详情：路由切换 / 加载 / 轮询
  // ---------------------------------------------------------------------------
  function updateDocTitle() {
    const job = state.detail.job;
    if (state.jobId && job) document.title = `${job.title} · 工作台 · CallScribe`;
    else if (state.jobId) document.title = '任务详情 · CallScribe';
    else document.title = '工作台 · CallScribe';
  }

  function updateRoute(route) {
    const jobId = route.jobId || null;
    const valid = jobId ? route.validJobId !== false : false;
    if (state.jobId === jobId) return;

    stopDetailPoll();
    const d = state.detail;
    d.job = null;
    d.json = '';
    d.error = null;
    d.notFound = false;
    d.loading = false;
    d.inlineError = null;
    d.failCount = 0;
    d.editing = null;
    d.retrying = false;
    state.exportOpen = false;
    state.jobId = jobId;

    if (jobId && valid) {
      d.loading = true;
      updateDocTitle();
      renderDetail();
      renderQueueList();
      loadDetail(false);
    } else if (jobId) {
      d.notFound = true;
      updateDocTitle();
      renderDetail();
      renderQueueList();
    } else {
      updateDocTitle();
      renderDetail();
      renderQueueList();
    }
  }

  function stopDetailPoll() {
    const d = state.detail;
    if (d.pollTimer) {
      clearTimeout(d.pollTimer);
      d.pollTimer = null;
    }
  }

  function scheduleDetailPoll() {
    const d = state.detail;
    stopDetailPoll();
    if (state.destroyed || !state.jobId) return;
    const delay = DETAIL_POLL_MS * (document.hidden ? 3 : 1);
    d.pollTimer = setTimeout(() => {
      d.pollTimer = null;
      if (!state.destroyed && state.jobId) loadDetail(true);
    }, delay);
  }

  function applyJob(job, force) {
    const d = state.detail;
    const serialized = JSON.stringify(job);
    if (!force && serialized === d.json) return;
    d.job = job;
    d.json = serialized;
    renderDetail();
    updateDocTitle();
  }

  async function loadDetail(isPoll) {
    const d = state.detail;
    const jobId = state.jobId;
    if (!jobId) return;
    stopDetailPoll();
    if (!isPoll) {
      d.loading = true;
      d.error = null;
      renderDetail();
    }
    try {
      const job = await ctx.api.getJob(jobId);
      if (state.destroyed || state.jobId !== jobId) return;
      d.loading = false;
      d.error = null;
      d.inlineError = null;
      d.failCount = 0;
      d.notFound = false;
      applyJob(job, false);
      if (job.status === 'queued' || job.status === 'processing') {
        scheduleDetailPoll();
      } else {
        stopDetailPoll();
        // 详情进入终态：立即刷新一次队列，保证左侧状态同步
        if (!state.queue.loading) loadQueue(false);
      }
    } catch (err) {
      if (state.destroyed || state.jobId !== jobId) return;
      d.loading = false;
      if (err instanceof ApiError && (err.status === 404 || err.code === 'JOB_NOT_FOUND')) {
        stopDetailPoll();
        d.notFound = true;
        d.job = null;
        d.json = '';
        d.error = null;
        d.editing = null;
        state.exportOpen = false;
        renderDetail();
        updateDocTitle();
        return;
      }
      if (d.job) {
        d.failCount += 1;
        if (d.failCount >= POLL_FAIL_LIMIT) {
          d.inlineError = errorText(err);
          stopDetailPoll();
        } else if (isPoll) {
          scheduleDetailPoll();
        }
        renderDetail();
      } else {
        d.error = errorText(err);
        stopDetailPoll();
        renderDetail();
      }
    }
  }

  function retryDetailInline() {
    const d = state.detail;
    d.failCount = 0;
    d.inlineError = null;
    renderDetail();
    loadDetail(true);
  }

  // ---------------------------------------------------------------------------
  // 详情：渲染
  // ---------------------------------------------------------------------------
  function renderDetail() {
    clear(detailCard);
    const d = state.detail;

    if (!state.jobId) {
      detailCard.append(buildEmptyDetail());
      return;
    }
    if (d.notFound) {
      detailCard.append(buildNotFoundDetail());
      return;
    }
    if (d.error && !d.job) {
      detailCard.append(buildDetailError());
      return;
    }
    if (!d.job) {
      detailCard.append(buildDetailSkeleton());
      return;
    }

    const job = d.job;
    detailCard.append(buildDetailHeader(job));
    if (d.inlineError) {
      detailCard.append(
        el('div', { class: 'detail-inline-error' }, ui.inlineErrorBar(`加载失败：${d.inlineError}`, retryDetailInline))
      );
    }
    const body = el('div', { class: 'detail-body' });
    detailCard.append(body);
    if (job.status === 'completed') {
      if (job.is_demo) body.append(buildDemoBanner());
      body.append(buildSummaryCard(job));
      body.append(buildSpeakersBar(job));
      body.append(buildTranscript(job));
    } else if (job.status === 'processing') {
      body.append(buildProcessing(job));
    } else if (job.status === 'queued') {
      body.append(buildQueued());
    } else if (job.status === 'failed') {
      body.append(buildFailed(job));
    } else {
      body.append(el('p', { class: 'muted-text' }, '未知的任务状态。'));
    }
  }

  function buildDemoBanner() {
    return el(
      'div',
      { class: 'demo-banner', role: 'note' },
      iconElement('alert-triangle', 18, 'demo-banner-icon'),
      el('span', null, '演示引擎生成内容，非真实语音识别结果')
    );
  }

  function buildEmptyDetail() {
    return el(
      'div',
      { class: 'detail-empty' },
      el('div', { class: 'empty-illus' }, iconElement('wave', 40)),
      el('h3', { class: 'empty-title' }, '选择或上传一段录音开始'),
      el('p', { class: 'empty-desc' }, '左侧上传录音后，这里会展示转写全文、摘要与导出操作。')
    );
  }

  function buildNotFoundDetail() {
    return el(
      'div',
      { class: 'detail-empty' },
      el('div', { class: 'empty-icon-plain' }, iconElement('file-audio', 40)),
      el('h3', { class: 'empty-title' }, '任务不存在或已被删除'),
      el(
        'div',
        { class: 'empty-actions' },
        el('a', { class: 'btn btn-primary', href: '#/workbench' }, '返回工作台'),
        el('a', { class: 'link-btn empty-link', href: '#/history' }, '查看历史记录')
      )
    );
  }

  function buildDetailError() {
    const retry = el(
      'button',
      { class: 'btn btn-secondary', type: 'button' },
      iconElement('refresh', 16),
      el('span', null, '重试')
    );
    retry.addEventListener('click', () => {
      const d = state.detail;
      d.failCount = 0;
      loadDetail(false);
    });
    return el(
      'div',
      { class: 'detail-empty detail-error' },
      el('div', { class: 'empty-icon-plain' }, iconElement('x-circle', 40)),
      el('h3', { class: 'empty-title' }, `加载失败：${state.detail.error || '未知错误'}`),
      el('div', { class: 'empty-actions' }, retry)
    );
  }

  function buildDetailSkeleton() {
    return el(
      'div',
      { class: 'detail-skeleton', 'aria-hidden': 'true' },
      el('div', { class: 'skeleton sk-line sk-title' }),
      el('div', { class: 'skeleton sk-line sk-w62' }),
      el(
        'div',
        { class: 'summary-card sk-card' },
        el('div', { class: 'skeleton sk-line sk-w20 sk-strong' }),
        el('div', { class: 'skeleton sk-line sk-w95' }),
        el('div', { class: 'skeleton sk-line sk-w88' }),
        el('div', { class: 'skeleton sk-line sk-w64' })
      ),
      el(
        'div',
        { class: 'seg-list sk-segs' },
        [0, 1, 2].map(() =>
          el(
            'div',
            { class: 'seg sk-seg' },
            el('div', { class: 'skeleton sk-line sk-ts' }),
            el(
              'div',
              { class: 'seg-main' },
              el('div', { class: 'skeleton sk-line sk-w30' }),
              el('div', { class: 'skeleton sk-line sk-w92' })
            )
          )
        )
      )
    );
  }

  // 详情头部 ---------------------------------------------------------------
  function buildDetailHeader(job) {
    const head = el('div', { class: 'detail-head' });

    // 第一行：标题 + 操作区
    const actions = el('div', { class: 'detail-actions' });
    actions.append(buildExportControl(job));
    if (job.status === 'failed') {
      const retrying = state.detail.retrying;
      const retryBtn = el(
        'button',
        {
          class: 'btn btn-primary btn-compact',
          type: 'button',
          title: '重新处理该任务',
          disabled: retrying || null
        },
        retrying ? iconElement('loader', 16) : iconElement('refresh', 16),
        el('span', null, retrying ? '重试中…' : '重试')
      );
      retryBtn.addEventListener('click', retryCurrentJob);
      actions.append(retryBtn);
    }
    const delBtn = el(
      'button',
      { class: 'btn btn-ghost btn-danger-ghost btn-compact', type: 'button', title: '删除该任务' },
      iconElement('trash', 16),
      el('span', null, '删除')
    );
    delBtn.addEventListener('click', deleteCurrentJob);
    actions.append(delBtn);

    head.append(
      el(
        'div',
        { class: 'detail-title-row' },
        el('h2', { class: 'detail-title', title: job.title || '' }, job.title || '未命名通话'),
        actions
      )
    );

    // 第二行：元信息
    const meta = [];
    if (job.original_filename) meta.push(job.original_filename);
    meta.push(fmt.formatBytes(job.file_size));
    meta.push(fmt.formatDurationMs(job.duration_ms));
    if (job.channels !== null && job.channels !== undefined) {
      meta.push(`${job.channels} 声道（${job.channels >= 2 ? '双声道' : '单声道'}）`);
    }
    const timeIso = job.completed_at || job.created_at;
    meta.push(fmt.formatDateTime(timeIso));
    head.append(el('div', { class: 'detail-meta', title: timeIso ? `UTC ${timeIso}` : null }, meta.join(' · ')));

    // 第三行：引擎徽章
    const badges = el('div', { class: 'detail-badges' });
    if (job.engine_used === 'demo') {
      badges.append(
        el('span', { class: 'badge badge-demo' }, iconElement('flask', 12), el('span', null, '演示引擎')),
        ui.demoBadge()
      );
    } else if (job.engine_used === 'local') {
      badges.append(el('span', { class: 'badge badge-local' }, iconElement('cpu', 12), el('span', null, '本地 faster-whisper')));
    } else if (job.engine_used === 'cloud') {
      badges.append(el('span', { class: 'badge badge-cloud' }, iconElement('server', 12), el('span', null, '云端 ASR')));
    } else {
      badges.append(
        el('span', { class: 'badge badge-neutral' }, ui.engineLabel(job.engine_requested)),
        el('span', { class: 'badge badge-neutral' }, '待解析')
      );
    }
    head.append(badges);
    return head;
  }

  function buildExportControl(job) {
    const canExport = job.status === 'completed';
    const wrap = el('div', { class: 'export-wrap' });
    const btn = el(
      'button',
      {
        class: 'btn btn-secondary btn-compact',
        type: 'button',
        'aria-haspopup': 'menu',
        'aria-expanded': state.exportOpen ? 'true' : 'false',
        disabled: !canExport || null,
        title: canExport ? '导出转写记录' : '任务完成后可导出'
      },
      iconElement('download', 16),
      el('span', null, '导出'),
      iconElement('chevron-down', 14)
    );
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      if (!canExport) return;
      state.exportOpen = !state.exportOpen;
      renderDetail();
      const again = detailCard.querySelector('.export-wrap .btn');
      if (again) again.focus();
    });
    wrap.append(btn);

    if (canExport && state.exportOpen) {
      const menu = el('div', { class: 'export-menu', role: 'menu', 'aria-label': '导出格式' });
      if (job.is_demo) {
        menu.append(el('div', { class: 'export-notice' }, '导出文件将包含演示数据标注'));
      }
      for (const f of EXPORT_FORMATS) {
        const item = el(
          'a',
          {
            class: 'export-item',
            role: 'menuitem',
            href: `/api/jobs/${encodeURIComponent(job.id)}/export?format=${f.fmt}`,
            download: ''
          },
          iconElement(f.icon, 16, 'export-icon'),
          el('span', { class: 'export-label' }, f.label),
          el('span', { class: 'export-ext' }, f.ext)
        );
        item.addEventListener('click', () => {
          setTimeout(() => {
            if (state.destroyed || !state.exportOpen) return;
            state.exportOpen = false;
            renderDetail();
          }, 0);
        });
        menu.append(item);
      }
      wrap.append(menu);
    }
    return wrap;
  }

  // 已完成视图 ---------------------------------------------------------------
  function buildSummaryCard(job) {
    const s = job.summary;
    const card = el('section', { class: 'summary-card', 'aria-label': '摘要' });

    const right = el('div', { class: 'summary-source' });
    if (s) {
      if (s.source === 'llm') {
        right.append(
          el(
            'span',
            { class: 'badge badge-brand', title: s.model ? `AI 模型：${s.model}` : 'AI 摘要' },
            iconElement('sparkles', 12),
            el('span', null, 'AI 摘要')
          )
        );
      } else if (s.source === 'rule' && s.fallback_reason) {
        right.append(
          el(
            'span',
            { class: 'badge badge-demo' },
            iconElement('alert-triangle', 12),
            el('span', null, '规则摘要 · AI 不可用已回退')
          )
        );
        right.append(el('div', { class: 'fallback-reason' }, s.fallback_reason));
      } else {
        right.append(el('span', { class: 'badge badge-neutral' }, el('span', null, '规则摘要')));
      }
    }
    card.append(el('div', { class: 'summary-head' }, el('h3', { class: 'summary-title' }, '摘要'), right));

    if (!s) {
      card.append(el('p', { class: 'sum-empty summary-empty' }, '暂无摘要'));
      return card;
    }

    card.append(el('p', { class: 'summary-text' }, s.summary || ''));

    const cols = el('div', { class: 'summary-cols' });

    // 关键要点
    const kp = el('div', { class: 'sum-section' });
    kp.append(el('h4', { class: 'sum-h' }, iconElement('list', 14), el('span', null, '关键要点')));
    if (Array.isArray(s.key_points) && s.key_points.length) {
      kp.append(el('ul', { class: 'keypoints' }, s.key_points.map((t) => el('li', null, String(t)))));
    } else {
      kp.append(el('p', { class: 'sum-empty' }, '暂无要点'));
    }

    // 待办事项
    const ai = el('div', { class: 'sum-section' });
    ai.append(el('h4', { class: 'sum-h' }, iconElement('square-check', 14), el('span', null, '待办事项')));
    if (Array.isArray(s.action_items) && s.action_items.length) {
      ai.append(
        el(
          'ul',
          { class: 'action-items' },
          s.action_items.map((t) => el('li', null, iconElement('square', 16, 'ai-box'), el('span', null, String(t))))
        )
      );
    } else {
      ai.append(el('p', { class: 'sum-empty' }, '未识别到明确待办事项'));
    }
    cols.append(kp, ai);
    card.append(cols);

    // 关键词
    const kw = el('div', { class: 'sum-section sum-keywords' });
    kw.append(el('h4', { class: 'sum-h' }, iconElement('tag', 14), el('span', null, '关键词')));
    if (Array.isArray(s.keywords) && s.keywords.length) {
      kw.append(el('div', { class: 'chips' }, s.keywords.map((k) => el('span', { class: 'chip' }, String(k)))));
    } else {
      kw.append(el('p', { class: 'sum-empty' }, '暂无关键词'));
    }
    card.append(kw);
    return card;
  }

  function buildSpeakersBar(job) {
    const wrap = el('section', { class: 'speakers-bar', 'aria-label': '说话人' });
    wrap.append(el('h3', { class: 'section-h' }, '说话人'));
    const chips = el('div', { class: 'speaker-chips' });
    const editing = state.detail.editing;

    for (const sp of job.speakers || []) {
      const colors = fmt.speakerColors(sp.role, sp.channel);
      if (editing && editing.speakerId === sp.speaker_id) {
        chips.append(buildSpeakerEditor(sp, colors, editing));
        continue;
      }
      const chip = el('div', { class: 'speaker-chip' });
      chip.style.setProperty('--sp-main', colors.main);
      chip.style.setProperty('--sp-soft', colors.soft);
      chip.style.setProperty('--sp-ink', colors.ink);
      chip.append(
        el('span', { class: 'sp-dot', 'aria-hidden': 'true' }),
        el('span', { class: 'sp-name', title: sp.name }, sp.name),
        el('span', { class: 'sp-count' }, `${sp.segment_count} 段`)
      );
      const editBtn = el(
        'button',
        { class: 'chip-edit-btn', type: 'button', 'aria-label': `重命名说话人 ${sp.name}`, title: '重命名说话人' },
        iconElement('pencil', 14)
      );
      editBtn.addEventListener('click', () => {
        state.detail.editing = { speakerId: sp.speaker_id, name: sp.name, error: null, saving: false, errEl: null };
        renderDetail();
        focusSpeakerEditor();
      });
      chip.append(editBtn);
      chips.append(chip);
    }
    wrap.append(chips);

    if (editing && editing.error) {
      const errEl = el('div', { class: 'speaker-edit-error', role: 'alert' }, editing.error);
      editing.errEl = errEl;
      wrap.append(errEl);
    } else if (editing) {
      editing.errEl = null;
    }
    return wrap;
  }

  function buildSpeakerEditor(sp, colors, editing) {
    const chip = el('div', { class: 'speaker-chip is-editing' });
    chip.style.setProperty('--sp-main', colors.main);
    chip.style.setProperty('--sp-soft', colors.soft);
    chip.style.setProperty('--sp-ink', colors.ink);
    chip.append(el('span', { class: 'sp-dot', 'aria-hidden': 'true' }));

    const input = el('input', {
      class: `input chip-input${editing.error ? ' is-error' : ''}`,
      type: 'text',
      maxlength: '20',
      autocomplete: 'off',
      spellcheck: 'false',
      'aria-label': `重命名说话人 ${sp.name}`,
      title: '输入新的说话人名称（1–20 个字符），Enter 保存，Esc 取消'
    });
    input.value = editing.name || '';
    input.disabled = Boolean(editing.saving);

    input.addEventListener('input', () => {
      editing.name = input.value;
      if (editing.error) {
        editing.error = null;
        input.classList.remove('is-error');
        if (editing.errEl) editing.errEl.remove();
        editing.errEl = null;
      }
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        saveSpeakerEdit();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        cancelSpeakerEdit();
      }
    });

    const okBtn = el(
      'button',
      { class: 'chip-btn chip-btn-ok', type: 'button', 'aria-label': '保存说话人名称', title: '保存（Enter）', disabled: editing.saving || null },
      iconElement('check', 16)
    );
    okBtn.addEventListener('click', saveSpeakerEdit);

    const cancelBtn = el(
      'button',
      { class: 'chip-btn chip-btn-cancel', type: 'button', 'aria-label': '取消重命名', title: '取消（Esc）', disabled: editing.saving || null },
      iconElement('x', 15)
    );
    cancelBtn.addEventListener('click', cancelSpeakerEdit);

    chip.append(input, okBtn, cancelBtn);
    return chip;
  }

  function focusSpeakerEditor() {
    const input = detailCard.querySelector('.chip-input');
    if (input) {
      input.focus();
      input.select();
    }
  }

  function cancelSpeakerEdit() {
    if (state.detail.editing && state.detail.editing.saving) return;
    state.detail.editing = null;
    renderDetail();
  }

  async function saveSpeakerEdit() {
    const d = state.detail;
    const editing = d.editing;
    const job = d.job;
    if (!editing || !job || editing.saving) return;

    const raw = editing.name || '';
    const name = raw.trim();
    const invalid = name.length < 1 || name.length > 20 || /[\u0000-\u001F\u007F]/.test(raw);
    if (invalid) {
      editing.error = '名字需为 1–20 个字符';
      renderDetail();
      focusSpeakerEditor();
      return;
    }

    editing.saving = true;
    const input = detailCard.querySelector('.chip-input');
    if (input) input.disabled = true;
    const buttons = detailCard.querySelectorAll('.chip-btn');
    buttons.forEach((b) => {
      b.disabled = true;
    });

    try {
      const resp = await ctx.api.renameSpeakers(job.id, [{ speaker_id: editing.speakerId, name }]);
      if (state.destroyed || state.jobId !== job.id) return;
      const speakers = resp && Array.isArray(resp.speakers) ? resp.speakers : null;
      if (speakers) {
        job.speakers = speakers;
        const updatedSpeaker = speakers.find((s) => s.speaker_id === editing.speakerId);
        if (updatedSpeaker) {
          for (const seg of job.segments || []) {
            if (seg.speaker_id === editing.speakerId) seg.speaker_name = updatedSpeaker.name;
          }
        }
      }
      d.editing = null;
      d.json = JSON.stringify(job);
      renderDetail();
      ctx.toast.success('已更新说话人名称');
    } catch (err) {
      editing.saving = false;
      if (state.destroyed) return;
      if (err instanceof ApiError && err.status === 404) {
        d.editing = null;
        ctx.toast.error(errorText(err));
        loadDetail(false);
        return;
      }
      ctx.toast.error(errorText(err));
      const again = detailCard.querySelector('.chip-input');
      if (again) {
        again.disabled = false;
        again.focus();
      }
      detailCard.querySelectorAll('.chip-btn').forEach((b) => {
        b.disabled = false;
      });
    }
  }

  function buildTranscript(job) {
    const wrap = el('section', { class: 'transcript', 'aria-label': '转写全文' });
    const segs = Array.isArray(job.segments) ? job.segments : [];
    const segCount = job.segment_count !== undefined && job.segment_count !== null ? job.segment_count : segs.length;
    wrap.append(
      el(
        'div',
        { class: 'transcript-head' },
        el('h3', { class: 'section-h' }, '转写全文'),
        el('span', { class: 'transcript-stats' }, `共 ${segCount} 段 · ${job.char_count || 0} 字`)
      )
    );
    if (!segs.length) {
      wrap.append(el('p', { class: 'sum-empty transcript-empty' }, '未识别到语音内容'));
      return wrap;
    }
    const list = el('div', { class: 'seg-list' });
    for (const seg of segs) {
      const colors = fmt.speakerColors(seg.role, seg.channel);
      const sp = el('span', { class: 'sp-dot', 'aria-hidden': 'true' });
      sp.style.background = colors.main;
      const roleBadge = el('span', { class: 'role-badge' }, fmt.ROLE_LABEL[seg.role] || '说话人');
      roleBadge.style.background = colors.soft;
      roleBadge.style.color = colors.ink;
      const main = el(
        'div',
        { class: 'seg-main' },
        el(
          'div',
          { class: 'seg-head' },
          sp,
          el('span', { class: 'seg-speaker', title: seg.speaker_name || '' }, seg.speaker_name || ''),
          roleBadge
        ),
        el('div', { class: 'seg-text' }, seg.text || '')
      );
      list.append(
        el(
          'div',
          { class: 'seg' },
          el(
            'div',
            { class: 'seg-ts', title: fmt.formatRangeTitle(seg.start || 0, seg.end || 0) },
            fmt.formatClock(seg.start || 0)
          ),
          main
        )
      );
    }
    wrap.append(list);
    return wrap;
  }

  // 处理中视图 ---------------------------------------------------------------
  function buildProcessing(job) {
    const frag = el('div', { class: 'processing' });
    const demo = job.engine_used === 'demo' || job.is_demo === true;
    if (demo) frag.append(buildDemoBanner());

    const pct = fmt.clampPct(job.progress);
    const proc = el('section', { class: 'proc-card', 'aria-label': '处理进度' });
    proc.append(
      el(
        'div',
        { class: 'proc-line' },
        el('div', { class: 'proc-pct' }, `${pct}%`),
        el(
          'div',
          { class: 'proc-info' },
          el('div', { class: 'proc-stage', title: job.stage_message || '' }, job.stage_message || '正在处理'),
          ui.progressBar({ value: pct, demo, large: true })
        )
      )
    );

    const curIdx = STEPS.findIndex((s) => s.key === job.stage);
    const steps = el('ol', { class: 'proc-steps', 'aria-label': '处理阶段' });
    STEPS.forEach((step, i) => {
      let cls = 'is-todo';
      if (curIdx >= 0 && i < curIdx) cls = 'is-done';
      else if (curIdx === i) cls = 'is-current';
      const li = el('li', { class: `proc-step ${cls}`, 'aria-current': curIdx === i ? 'step' : null });
      if (cls === 'is-done') li.append(iconElement('check-circle', 16, 'step-icon'));
      else if (cls === 'is-current') li.append(iconElement('loader', 16, 'step-icon'));
      else li.append(el('span', { class: 'step-dot', 'aria-hidden': 'true' }));
      li.append(el('span', { class: 'step-label' }, step.label));
      steps.append(li);
    });
    proc.append(steps);
    frag.append(proc);

    // 下方骨架：摘要骨架（3 行）+ 分段骨架（3 行）
    frag.append(
      el(
        'div',
        { class: 'summary-card sk-card', 'aria-hidden': 'true' },
        el('div', { class: 'skeleton sk-line sk-w64 sk-strong' }),
        el('div', { class: 'skeleton sk-line sk-w95' }),
        el('div', { class: 'skeleton sk-line sk-w88' })
      )
    );
    frag.append(
      el(
        'div',
        { class: 'seg-list sk-segs', 'aria-hidden': 'true' },
        [0, 1, 2].map(() =>
          el(
            'div',
            { class: 'seg sk-seg' },
            el('div', { class: 'skeleton sk-line sk-ts' }),
            el(
              'div',
              { class: 'seg-main' },
              el('div', { class: 'skeleton sk-line sk-w30' }),
              el('div', { class: 'skeleton sk-line sk-w92' })
            )
          )
        )
      )
    );
    return frag;
  }

  // 排队中视图 ---------------------------------------------------------------
  function buildQueued() {
    return el(
      'div',
      { class: 'queued-box' },
      el('div', { class: 'queued-icon' }, iconElement('clock', 28)),
      el('div', { class: 'queued-title' }, '排队等待中'),
      el('p', { class: 'queued-desc' }, '前面的任务完成后将自动开始，您可以留在本页等待结果。'),
      el('div', { class: 'queued-progress' }, ui.progressBar({ value: 0, queued: true, large: true }), el('span', { class: 'queued-pct' }, '0%'))
    );
  }

  // 失败视图 -----------------------------------------------------------------
  function buildFailed(job) {
    const card = el('section', { class: 'fail-card', role: 'alert' });
    card.append(el('h3', { class: 'fail-title' }, iconElement('alert-triangle', 18), el('span', null, '转写失败')));
    card.append(el('p', { class: 'fail-msg' }, job.error_message || '任务处理失败，请重试'));
    if (job.error_code) card.append(el('div', { class: 'fail-code' }, `错误码：${job.error_code}`));
    if (ENGINE_HINT_CODES.includes(job.error_code)) {
      card.append(el('a', { class: 'fail-link', href: '#/settings' }, '前往设置查看引擎状态 →'));
    }
    const retrying = state.detail.retrying;
    const retryBtn = el(
      'button',
      { class: 'btn btn-primary', type: 'button', disabled: retrying || null },
      retrying ? iconElement('loader', 16) : iconElement('refresh', 16),
      el('span', null, retrying ? '重试中…' : '重试')
    );
    retryBtn.addEventListener('click', retryCurrentJob);
    const delBtn = el(
      'button',
      { class: 'btn btn-secondary', type: 'button' },
      iconElement('trash', 16),
      el('span', null, '删除')
    );
    delBtn.addEventListener('click', deleteCurrentJob);
    card.append(el('div', { class: 'fail-actions' }, retryBtn, delBtn));
    return card;
  }

  // 详情操作 -----------------------------------------------------------------
  async function retryCurrentJob() {
    const d = state.detail;
    const job = d.job;
    if (!job || d.retrying) return;
    d.retrying = true;
    renderDetail();
    try {
      const updated = await ctx.api.retryJob(job.id);
      if (state.destroyed || state.jobId !== job.id) return;
      d.retrying = false;
      d.failCount = 0;
      d.inlineError = null;
      d.editing = null;
      if (updated && typeof updated === 'object') {
        d.job = updated;
        d.json = JSON.stringify(updated);
      }
      renderDetail();
      updateDocTitle();
      ctx.toast.success('已重新加入队列');
      scheduleDetailPoll();
      loadQueue(false);
    } catch (err) {
      d.retrying = false;
      if (state.destroyed) return;
      renderDetail();
      ctx.toast.error(errorText(err));
    }
  }

  async function deleteCurrentJob() {
    const d = state.detail;
    const job = d.job;
    if (!job) return;
    const ok = await ctx.confirm({
      title: '删除这个任务？',
      message: `「${job.title}」的转写记录与上传的音频文件将被永久删除，无法恢复。`,
      confirmLabel: '删除',
      danger: true
    });
    if (!ok || state.destroyed) return;
    try {
      await ctx.api.deleteJob(job.id);
      if (state.destroyed) return;
      ctx.toast.success('已删除');
      if (state.jobId === job.id) {
        stopDetailPoll();
        if (location.hash === `#/workbench/${job.id}`) {
          location.hash = '#/workbench';
        } else {
          updateRoute({ name: 'workbench', jobId: null });
        }
      }
      loadQueue(false);
    } catch (err) {
      if (!state.destroyed) ctx.toast.error(errorText(err));
    }
  }

  // ---------------------------------------------------------------------------
  // 事件绑定
  // ---------------------------------------------------------------------------
  function onDocClick(e) {
    if (!state.exportOpen) return;
    const wrap = detailCard.querySelector('.export-wrap');
    if (wrap && e.target instanceof Node && wrap.contains(e.target)) return;
    state.exportOpen = false;
    renderDetail();
  }

  function onDocKeydown(e) {
    if (e.key === 'Escape' && state.exportOpen) {
      state.exportOpen = false;
      renderDetail();
      const btn = detailCard.querySelector('.export-wrap .btn');
      if (btn) btn.focus();
    }
  }

  dropzone.addEventListener('click', () => fileInput.click());
  dropzone.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      fileInput.click();
    }
  });
  fileInput.addEventListener('change', () => {
    const files = fileInput.files ? Array.from(fileInput.files) : [];
    fileInput.value = '';
    if (files.length) enqueueFiles(files);
  });

  let dragDepth = 0;
  function setDragActive(on) {
    dropzone.classList.toggle('is-dragover', on);
    dzMain.textContent = on ? '松开即可上传' : '拖拽录音文件到这里，或点击选择';
  }
  dropzone.addEventListener('dragenter', (e) => {
    e.preventDefault();
    dragDepth += 1;
    setDragActive(true);
  });
  dropzone.addEventListener('dragover', (e) => {
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
  });
  dropzone.addEventListener('dragleave', (e) => {
    e.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) setDragActive(false);
  });
  dropzone.addEventListener('drop', (e) => {
    e.preventDefault();
    dragDepth = 0;
    setDragActive(false);
    const files = e.dataTransfer && e.dataTransfer.files ? Array.from(e.dataTransfer.files) : [];
    if (files.length) enqueueFiles(files);
  });

  function preventWindowFileDrop(e) {
    if (e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files')) e.preventDefault();
  }
  window.addEventListener('dragover', preventWindowFileDrop);
  window.addEventListener('drop', preventWindowFileDrop);

  qRefreshBtn.addEventListener('click', () => {
    state.queueFailCount = 0;
    loadQueue(true);
  });

  document.addEventListener('click', onDocClick);
  document.addEventListener('keydown', onDocKeydown);

  // ---------------------------------------------------------------------------
  // 启动
  // ---------------------------------------------------------------------------
  updateHeadHint();
  updateDocTitle();
  renderQueueHead();
  loadQueue(false);
  updateRoute(initialRoute || { name: 'workbench', jobId: null });

  return {
    update(route) {
      updateRoute(route);
    },
    isDirty() {
      return false;
    },
    onShellUpdate() {
      updateHeadHint();
      refreshUploadLimit();
      // 顶栏点击「服务不可用」重新连接成功后，自动重试此前失败的队列/详情加载
      if (state.queue.error) {
        state.queueFailCount = 0;
        loadQueue(true);
      }
      const d = state.detail;
      if (d.error) loadDetail(false);
      else if (d.inlineError) retryDetailInline();
    },
    destroy() {
      state.destroyed = true;
      clearQueuePollTimer();
      stopDetailPoll();
      window.removeEventListener('dragover', preventWindowFileDrop);
      window.removeEventListener('drop', preventWindowFileDrop);
      document.removeEventListener('click', onDocClick);
      document.removeEventListener('keydown', onDocKeydown);
      document.title = 'CallScribe · 通话录音转写工作台';
    }
  };
}

// ---------------------------------------------------------------------------
// 小型表单控件助手
// ---------------------------------------------------------------------------
function makeSelect(options, ariaLabel) {
  const sel = el('select', { class: 'select select-sm', 'aria-label': ariaLabel });
  for (const [value, text] of options) sel.append(el('option', { value }, text));
  return sel;
}

function wrapSelect(sel) {
  return el('span', { class: 'select-wrap' }, sel, iconElement('chevron-down', 14, 'select-arrow'));
}
