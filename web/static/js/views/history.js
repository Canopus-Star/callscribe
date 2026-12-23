// 历史记录视图：统计卡 + 搜索（防抖 300ms）+ 状态筛选 + 表格 + 分页 + 重试 / 删除。
// 当前页存在 queued / processing 任务时每 2000ms 轮询列表；连续失败 3 次后暂停并显示内联错误条。

import { el, clear } from '../dom.js';
import { iconElement } from '../icons.js';
import * as fmt from '../format.js';
import * as ui from '../ui.js';
import { errorText } from '../api.js';

const PAGE_SIZE = 10;
const POLL_MS = 2000;
const POLL_FAIL_LIMIT = 3;
const SEARCH_DEBOUNCE_MS = 300;

const STATUS_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'queued', label: '排队中' },
  { value: 'processing', label: '处理中' },
  { value: 'completed', label: '已完成' },
  { value: 'failed', label: '失败' }
];

export function mount(root, ctx) {
  const state = {
    destroyed: false,
    q: '',
    status: '',
    page: 1,
    items: [],
    total: 0,
    pages: 0,
    loaded: false,
    listLoading: false,
    listError: null,
    stats: null,
    statsLoading: false,
    failCount: 0,
    pollTimer: null,
    debounceTimer: null,
    busy: false,
    lastListSig: '',
    lastStatsSig: '',
    // 请求序号：只采纳最新一次请求的响应，乱序返回的旧响应一律丢弃
    listReqSeq: 0,
    statsReqSeq: 0
  };

  // ---------------------------------------------------------------------------
  // 页面骨架
  // ---------------------------------------------------------------------------
  const refreshBtn = el(
    'button',
    { class: 'btn btn-secondary', type: 'button', title: '刷新列表与统计' },
    iconElement('refresh', 16),
    el('span', null, '刷新')
  );
  const pageHead = el(
    'div',
    { class: 'page-head' },
    el(
      'div',
      { class: 'page-head-left' },
      el('h1', { class: 'page-title' }, '历史记录'),
      el('p', { class: 'page-sub' }, '查看全部转写任务，支持关键词搜索与状态筛选')
    ),
    el('div', { class: 'page-head-actions' }, refreshBtn)
  );

  const statsGrid = el('div', { class: 'stats-grid', 'aria-label': '任务统计' });

  // 工具栏
  const searchInput = el('input', {
    class: 'input search-input',
    type: 'text',
    placeholder: '搜索标题、文件名或转写文本…',
    maxlength: '100',
    'aria-label': '搜索标题、文件名或转写文本',
    autocomplete: 'off',
    spellcheck: 'false'
  });
  const clearBtn = el(
    'button',
    { class: 'search-clear', type: 'button', 'aria-label': '清除搜索', title: '清除搜索', hidden: true },
    iconElement('x', 14)
  );
  const searchWrap = el(
    'div',
    { class: 'search-box' },
    iconElement('search', 16, 'search-icon'),
    searchInput,
    clearBtn
  );

  const segBtns = [];
  const segGroup = el('div', { class: 'segmented', role: 'group', 'aria-label': '按状态筛选' });
  for (const opt of STATUS_OPTIONS) {
    const btn = el(
      'button',
      {
        class: 'seg-btn',
        type: 'button',
        'data-status': opt.value,
        'aria-pressed': opt.value === '' ? 'true' : 'false'
      },
      opt.label
    );
    btn.addEventListener('click', () => {
      if (state.status === opt.value) return;
      state.status = opt.value;
      state.page = 1;
      syncSegmented();
      reloadList();
    });
    segBtns.push(btn);
    segGroup.append(btn);
  }
  function syncSegmented() {
    for (const btn of segBtns) {
      btn.setAttribute('aria-pressed', btn.dataset.status === state.status ? 'true' : 'false');
    }
  }

  const toolbar = el('div', { class: 'history-toolbar' }, searchWrap, segGroup);
  const errorSlot = el('div', { class: 'history-error-slot' });
  const tableSlot = el('div', { class: 'history-table-slot' });
  const pager = el('div', { class: 'pager' });
  const card = el('div', { class: 'card history-card' }, toolbar, errorSlot, tableSlot, pager);
  const page = el('div', { class: 'history-page' }, pageHead, statsGrid, card);
  root.append(page);

  // ---------------------------------------------------------------------------
  // 统计卡
  // ---------------------------------------------------------------------------
  function buildStatCard(label, value, opts = {}) {
    const valueNode = el('div', { class: `stat-value${opts.valueClass ? ` ${opts.valueClass}` : ''}` }, value);
    const nodes = [el('div', { class: 'stat-label' }, label), valueNode];
    if (opts.sub !== undefined && opts.sub !== null) {
      nodes.push(el('div', { class: 'stat-sub', title: opts.sub }, opts.sub));
    }
    return el('div', { class: 'stat-card' }, nodes);
  }

  function renderStats() {
    const s = state.stats;
    const sig = JSON.stringify(s || null) + '|' + String(state.statsLoading);
    if (sig === state.lastStatsSig) return;
    state.lastStatsSig = sig;
    clear(statsGrid);
    if (!s) {
      statsGrid.append(
        buildStatCard('全部任务', '--', { sub: state.statsLoading ? '加载中…' : '统计暂不可用' }),
        buildStatCard('已完成', '--'),
        buildStatCard('失败', '--'),
        buildStatCard('累计录音时长', '--')
      );
      return;
    }
    statsGrid.append(
      buildStatCard('全部任务', String(s.total_jobs ?? 0), { sub: `其中演示任务 ${s.demo_jobs ?? 0} 条` }),
      buildStatCard('已完成', String(s.completed_jobs ?? 0), { valueClass: 'is-success' }),
      buildStatCard('失败', String(s.failed_jobs ?? 0), { valueClass: (s.failed_jobs ?? 0) > 0 ? 'is-danger' : '' }),
      buildStatCard('累计录音时长', fmt.formatStatsDuration(s.total_duration_ms ?? 0))
    );
  }

  async function loadStats() {
    const seq = ++state.statsReqSeq;
    state.statsLoading = true;
    try {
      const data = await ctx.api.getStats();
      if (state.destroyed || seq !== state.statsReqSeq) return;
      state.stats = data && typeof data === 'object' ? data : null;
    } catch (err) {
      if (state.destroyed || seq !== state.statsReqSeq) return;
      // 统计失败不阻塞列表：保留旧值（若有），否则显示占位「--」
    } finally {
      if (!state.destroyed && seq === state.statsReqSeq) {
        state.statsLoading = false;
        renderStats();
      }
    }
  }

  // ---------------------------------------------------------------------------
  // 列表加载与轮询
  // ---------------------------------------------------------------------------
  function clearPollTimer() {
    if (state.pollTimer) {
      clearTimeout(state.pollTimer);
      state.pollTimer = null;
    }
  }

  function shouldPoll() {
    return state.items.some((j) => j.status === 'queued' || j.status === 'processing');
  }

  function schedulePoll() {
    clearPollTimer();
    if (state.destroyed) return;
    if (state.failCount >= POLL_FAIL_LIMIT) return;
    if (!shouldPoll()) return;
    const delay = POLL_MS * (document.hidden ? 3 : 1);
    state.pollTimer = setTimeout(() => {
      state.pollTimer = null;
      if (!state.destroyed) loadList(false);
    }, delay);
  }

  let reloadGuard = false;

  async function loadList(manual) {
    if (state.destroyed) return;
    // 每次发起（翻页 / 改筛选 / 搜索 / 刷新 / 轮询）都推进序号，过期响应返回时直接丢弃
    const seq = ++state.listReqSeq;
    clearPollTimer();
    state.listLoading = true;
    if (!state.loaded) renderList();
    let ok = false;
    const wasLoaded = state.loaded;
    const prevSig = state.items.map((j) => `${j.id}:${j.status}`).join('|');
    try {
      const params = { page: state.page, pageSize: PAGE_SIZE };
      if (state.status) params.status = state.status;
      if (state.q) params.q = state.q;
      const data = await ctx.api.listJobs(params);
      if (state.destroyed || seq !== state.listReqSeq) return;
      state.items = Array.isArray(data && data.items) ? data.items : [];
      state.total = Number(data && data.total) || 0;
      state.pages = Number(data && data.pages) || 0;
      state.loaded = true;
      state.listError = null;
      state.failCount = 0;
      ok = true;
      // 轮询发现任务状态变化时同步刷新统计卡
      const nextSig = state.items.map((j) => `${j.id}:${j.status}`).join('|');
      if (!manual && wasLoaded && prevSig && prevSig !== nextSig) loadStats();
      // 极端情况：当前页被删空但 total > 0（如并发的删除）→ 回退到最后一页
      if (!reloadGuard && state.items.length === 0 && state.total > 0 && state.page > 1) {
        const target = Math.max(1, state.pages || 1);
        if (target !== state.page) {
          reloadGuard = true;
          state.page = target;
          state.listLoading = false;
          await loadList(manual);
          reloadGuard = false;
          return;
        }
      }
    } catch (err) {
      if (state.destroyed || seq !== state.listReqSeq) return;
      state.failCount += 1;
      if (!state.loaded || manual || state.failCount >= POLL_FAIL_LIMIT) {
        state.listError = errorText(err);
      }
    }
    if (state.destroyed || seq !== state.listReqSeq) return;
    state.listLoading = false;
    renderList();
    schedulePoll();
  }

  function reloadList() {
    state.failCount = 0;
    loadList(true);
  }

  function reloadAll() {
    state.failCount = 0;
    loadStats();
    loadList(true);
  }

  // ---------------------------------------------------------------------------
  // 列表渲染
  // ---------------------------------------------------------------------------
  function buildEmptyState() {
    if (state.total === 0 && !state.q && !state.status) {
      return el(
        'div',
        { class: 'history-empty' },
        el('div', { class: 'empty-icon-plain' }, iconElement('clock', 36)),
        el('h3', { class: 'empty-title' }, '还没有转写记录'),
        el('p', { class: 'empty-desc' }, '上传第一段通话录音，几分钟内即可得到可检索的转写稿与摘要。'),
        el('div', { class: 'empty-actions' }, el('a', { class: 'btn btn-primary', href: '#/workbench' }, '去上传录音'))
      );
    }
    const resetBtn = el('button', { class: 'btn btn-secondary', type: 'button' }, '清除筛选条件');
    resetBtn.addEventListener('click', () => {
      searchInput.value = '';
      clearBtn.hidden = true;
      state.q = '';
      state.status = '';
      state.page = 1;
      syncSegmented();
      reloadList();
    });
    return el(
      'div',
      { class: 'history-empty' },
      el('div', { class: 'empty-icon-plain' }, iconElement('search', 36)),
      el('h3', { class: 'empty-title' }, '没有找到匹配的记录'),
      el('p', { class: 'empty-desc' }, '试试更换关键词，或清除筛选条件后重试。'),
      el('div', { class: 'empty-actions' }, resetBtn)
    );
  }

  function buildSkeletonTable() {
    const rows = [];
    for (let i = 0; i < 5; i += 1) {
      rows.push(
        el(
          'div',
          { class: 'sk-row' },
          el('div', { class: 'skeleton sk-w30 sk-grow' }),
          el('div', { class: 'skeleton sk-w8' }),
          el('div', { class: 'skeleton sk-w8' }),
          el('div', { class: 'skeleton sk-w8' }),
          el('div', { class: 'skeleton sk-w10' }),
          el('div', { class: 'skeleton sk-w8' })
        )
      );
    }
    return el('div', { class: 'sk-table', 'aria-hidden': 'true' }, rows);
  }

  function buildRow(job) {
    const tr = el('tr', { 'data-job-id': job.id });

    const titleLink = el('a', { class: 'h-title-link', href: `#/workbench/${job.id}`, title: job.title || '' }, job.title || '未命名通话');
    const tdTitle = el(
      'td',
      { class: 'col-title' },
      el('div', { class: 'h-title-main' }, titleLink),
      el('div', { class: 'h-sub', title: job.original_filename || '' }, job.original_filename || '—')
    );

    const tdStatus = el('td', null, ui.statusBadge(job.status));
    const tdEngine = el('td', null, ui.engineBadge(job.engine_used));
    const tdDuration = el('td', { class: 'num mono' }, fmt.formatDurationMs(job.duration_ms));
    const tdSpeakers = el('td', { class: 'num mono' }, job.speaker_count ? String(job.speaker_count) : '—');
    const tdTime = el('td', { class: 'mono time-cell', title: `UTC ${job.created_at || ''}` }, fmt.formatDateTime(job.created_at));

    const actions = el(
      'div',
      { class: 'row-actions' },
      el('a', { class: 'link-btn', href: `#/workbench/${job.id}` }, '查看'),
      job.status === 'failed'
        ? el('button', { class: 'link-btn', type: 'button', 'data-action': 'retry' }, '重试')
        : null,
      el('button', { class: 'link-btn link-danger', type: 'button', 'data-action': 'delete' }, '删除')
    );
    const tdActions = el('td', { class: 'col-actions' }, actions);

    tr.append(tdTitle, tdStatus, tdEngine, tdDuration, tdSpeakers, tdTime, tdActions);
    return tr;
  }

  function buildTable() {
    const colgroup = el(
      'colgroup',
      null,
      el('col', { class: 'c-title' }),
      el('col', { class: 'c-status' }),
      el('col', { class: 'c-engine' }),
      el('col', { class: 'c-duration' }),
      el('col', { class: 'c-speakers' }),
      el('col', { class: 'c-time' }),
      el('col', { class: 'c-actions' })
    );
    const thead = el(
      'thead',
      null,
      el(
        'tr',
        null,
        el('th', { scope: 'col' }, '标题'),
        el('th', { scope: 'col' }, '状态'),
        el('th', { scope: 'col' }, '引擎'),
        el('th', { scope: 'col', class: 'num' }, '时长'),
        el('th', { scope: 'col', class: 'num' }, '说话人'),
        el('th', { scope: 'col' }, '创建时间'),
        el('th', { scope: 'col', class: 'col-actions' }, '操作')
      )
    );
    const tbody = el('tbody', null, state.items.map((job) => buildRow(job)));
    tbody.addEventListener('click', onTableClick);
    const table = el('table', { class: 'history-table' }, colgroup, thead, tbody);
    return el('div', { class: 'table-wrap' }, table);
  }

  function buildPager() {
    if (!state.loaded || state.total <= 0) return '';
    const prevBtn = el(
      'button',
      { class: 'btn btn-secondary btn-page', type: 'button', disabled: state.page <= 1 || null },
      iconElement('chevron-left', 14),
      el('span', null, '上一页')
    );
    const nextBtn = el(
      'button',
      { class: 'btn btn-secondary btn-page', type: 'button', disabled: state.page >= state.pages || null },
      el('span', null, '下一页'),
      iconElement('chevron-right', 14)
    );
    prevBtn.addEventListener('click', () => goPage(state.page - 1));
    nextBtn.addEventListener('click', () => goPage(state.page + 1));
    return [
      el('div', { class: 'pager-info' }, `共 ${state.total} 条 · 第 ${state.page} / ${state.pages || 1} 页`),
      el('div', { class: 'pager-btns' }, prevBtn, nextBtn)
    ];
  }

  function goPage(next) {
    const target = Math.max(1, Math.min(state.pages || 1, next));
    if (target === state.page) return;
    state.page = target;
    state.failCount = 0;
    loadList(true);
    try {
      card.scrollIntoView({ block: 'start' });
    } catch (err) {
      /* ignore */
    }
  }

  function renderList() {
    const sig = JSON.stringify({
      items: state.items,
      total: state.total,
      page: state.page,
      pages: state.pages,
      loaded: state.loaded,
      loading: state.listLoading,
      error: state.listError,
      q: state.q,
      status: state.status
    });
    if (sig === state.lastListSig) return;
    state.lastListSig = sig;

    // 内联错误条
    clear(errorSlot);
    if (state.listError) {
      errorSlot.append(
        ui.inlineErrorBar(`加载失败：${state.listError}`, () => {
          state.failCount = 0;
          loadList(true);
        })
      );
    }

    // 表体
    clear(tableSlot);
    if (!state.loaded) {
      if (!state.listError) tableSlot.append(buildSkeletonTable());
    } else if (state.total === 0 || state.items.length === 0) {
      tableSlot.append(buildEmptyState());
    } else {
      tableSlot.append(buildTable());
    }

    // 分页
    clear(pager);
    const pagerNodes = buildPager();
    if (Array.isArray(pagerNodes)) pager.append(pagerNodes[0], pagerNodes[1]);
  }

  // ---------------------------------------------------------------------------
  // 行内操作：重试 / 删除
  // ---------------------------------------------------------------------------
  function onTableClick(e) {
    const btn = e.target instanceof Element ? e.target.closest('button[data-action]') : null;
    if (!btn) return;
    const tr = btn.closest('tr[data-job-id]');
    if (!tr) return;
    const job = state.items.find((j) => j.id === tr.dataset.jobId);
    if (!job) return;
    if (btn.dataset.action === 'retry') retryJob(job);
    else if (btn.dataset.action === 'delete') deleteJob(job);
  }

  async function retryJob(job) {
    if (state.busy) return;
    state.busy = true;
    try {
      await ctx.api.retryJob(job.id);
      if (state.destroyed) return;
      ctx.toast.success('已重新加入队列');
      reloadAll();
    } catch (err) {
      if (!state.destroyed) ctx.toast.error(errorText(err));
    } finally {
      state.busy = false;
    }
  }

  async function deleteJob(job) {
    if (state.busy) return;
    const ok = await ctx.confirm({
      title: '删除这条转写记录？',
      message: `「${job.title}」的转写记录与上传的音频文件将被永久删除，无法恢复。`,
      confirmLabel: '删除',
      danger: true
    });
    if (!ok || state.destroyed) return;
    state.busy = true;
    try {
      await ctx.api.deleteJob(job.id);
      if (state.destroyed) return;
      ctx.toast.success('已删除');
      if (state.items.length <= 1 && state.page > 1) state.page -= 1;
      reloadAll();
    } catch (err) {
      if (!state.destroyed) ctx.toast.error(errorText(err));
    } finally {
      state.busy = false;
    }
  }

  // ---------------------------------------------------------------------------
  // 搜索与工具栏事件
  // ---------------------------------------------------------------------------
  function applySearch() {
    const q = searchInput.value.trim().slice(0, 100);
    clearBtn.hidden = searchInput.value.length === 0;
    if (q === state.q) return;
    state.q = q;
    state.page = 1;
    reloadList();
  }

  searchInput.addEventListener('input', () => {
    clearBtn.hidden = searchInput.value.length === 0;
    clearTimeout(state.debounceTimer);
    state.debounceTimer = setTimeout(() => {
      state.debounceTimer = null;
      applySearch();
    }, SEARCH_DEBOUNCE_MS);
  });

  searchInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      clearTimeout(state.debounceTimer);
      state.debounceTimer = null;
      applySearch();
    }
  });

  clearBtn.addEventListener('click', () => {
    searchInput.value = '';
    clearBtn.hidden = true;
    clearTimeout(state.debounceTimer);
    state.debounceTimer = null;
    searchInput.focus();
    if (state.q !== '' || state.page !== 1) {
      state.q = '';
      state.page = 1;
      reloadList();
    }
  });

  refreshBtn.addEventListener('click', () => {
    reloadAll();
  });

  // ---------------------------------------------------------------------------
  // 启动
  // ---------------------------------------------------------------------------
  renderStats();
  renderList();
  loadStats();
  loadList(true);

  return {
    update() {
      /* 历史页没有子路由；忽略同视图内的路由更新 */
    },
    isDirty() {
      return false;
    },
    onShellUpdate() {
      /* 无需响应顶栏状态变化 */
    },
    destroy() {
      state.destroyed = true;
      // 令所有在途请求的响应作废
      state.listReqSeq += 1;
      state.statsReqSeq += 1;
      clearPollTimer();
      clearTimeout(state.debounceTimer);
      state.debounceTimer = null;
    }
  };
}
