// CallScribe 前端入口：应用外壳（顶栏状态区）、hash 路由分发、共享状态（health / settings）、
// Toast 与确认模态框。视图按需挂载并在离开时销毁（清理轮询定时器与事件监听）。

import { api, errorText } from './api.js';
import { parseRoute } from './router.js';
import { el, clear } from './dom.js';
import * as fmt from './format.js';
import { createToasts, confirmDialog } from './ui.js';
import * as Workbench from './views/workbench.js';
import * as History from './views/history.js';
import * as Settings from './views/settings.js';

const state = {
  health: null,
  settings: null,
  healthError: false,
  booted: false
};

const viewRoot = document.getElementById('view-root');
const statusArea = document.getElementById('status-area');
const toastRoot = document.getElementById('toast-root');
const toasts = createToasts(toastRoot);

let current = null; // { kind: 'workbench' | 'history' | 'settings', controller }

const TITLES = {
  workbench: '工作台 · CallScribe',
  history: '历史记录 · CallScribe',
  settings: '设置 · CallScribe'
};

// ---------------------------------------------------------------------------
// 顶栏状态区：演示模式胶囊 / 引擎摘要胶囊 / 服务不可用
// ---------------------------------------------------------------------------
function renderStatusArea() {
  clear(statusArea);
  if (!state.booted) return;

  if (state.healthError || !state.health) {
    const btn = el(
      'button',
      { class: 'pill pill-danger', type: 'button', title: '无法连接本地服务，点击重新检查' },
      el('span', null, '服务不可用')
    );
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      await fetchShell();
      if (current && current.controller && typeof current.controller.onShellUpdate === 'function') {
        current.controller.onShellUpdate();
      }
    });
    statusArea.append(btn);
    return;
  }

  const h = state.health;
  if (h.demo_mode) {
    statusArea.append(
      el(
        'a',
        {
          class: 'pill pill-demo',
          href: '#/settings',
          title: '当前无可用真实转写引擎，auto 将使用离线演示引擎（生成演示数据）'
        },
        el('span', { class: 'pill-dot', 'aria-hidden': 'true' }),
        el('span', null, '演示模式')
      )
    );
  }
  const engLabel = fmt.ENGINE_PILL[h.auto_engine] || h.auto_engine || '—';
  statusArea.append(
    el(
      'a',
      { class: 'pill pill-engine', href: '#/settings', title: '查看引擎状态与设置' },
      `引擎：${engLabel}`
    )
  );
}

// ---------------------------------------------------------------------------
// 共享状态：GET /api/health + GET /api/settings（并行；失败不阻塞页面）
// ---------------------------------------------------------------------------
async function fetchShell() {
  const [h, s] = await Promise.allSettled([api.getHealth(), api.getSettings()]);
  if (h.status === 'fulfilled' && h.value && typeof h.value === 'object') {
    state.health = h.value;
    state.healthError = false;
  } else {
    state.healthError = true;
  }
  if (s.status === 'fulfilled' && s.value && typeof s.value === 'object') {
    state.settings = s.value;
  }
  state.booted = true;
  renderStatusArea();
}

const ctx = {
  api,
  state,
  toast: toasts,
  confirm: confirmDialog,
  getMaxUploadMb() {
    if (state.health && state.health.queue && Number.isFinite(Number(state.health.queue.max_upload_mb))) {
      return Number(state.health.queue.max_upload_mb);
    }
    if (state.settings && Number.isFinite(Number(state.settings.max_upload_mb))) {
      return Number(state.settings.max_upload_mb);
    }
    return 200;
  },
  async onSettingsSaved(settings) {
    if (settings && typeof settings === 'object') state.settings = settings;
    try {
      const h = await api.getHealth();
      if (h && typeof h === 'object') {
        state.health = h;
        state.healthError = false;
      }
    } catch (err) {
      /* 健康检查失败时保留旧状态；下次检查或点击胶囊重试 */
    }
    renderStatusArea();
    if (current && current.controller && typeof current.controller.onShellUpdate === 'function') {
      current.controller.onShellUpdate();
    }
  }
};

// ---------------------------------------------------------------------------
// 路由分发
// ---------------------------------------------------------------------------
function setActiveNav(kind) {
  const links = document.querySelectorAll('.mainnav a[data-nav]');
  links.forEach((a) => {
    const active = a.dataset.nav === kind;
    a.classList.toggle('is-active', active);
    if (active) a.setAttribute('aria-current', 'page');
    else a.removeAttribute('aria-current');
  });
}

function handleRoute() {
  const route = parseRoute(location.hash);
  if (route.redirect) {
    location.replace(route.redirect);
    return;
  }
  const kind = route.name;

  if (current && current.kind === kind) {
    current.controller.update(route);
    setActiveNav(kind);
    return;
  }

  // 离开设置页前的未保存修改确认
  if (current && current.controller && typeof current.controller.isDirty === 'function' && current.controller.isDirty()) {
    const leave = window.confirm('设置有未保存的修改，确定离开吗？');
    if (!leave) {
      location.hash = '#/settings';
      return;
    }
  }

  if (current) {
    try {
      current.controller.destroy();
    } catch (err) {
      /* 忽略销毁异常，继续挂载新视图 */
    }
    current = null;
  }

  clear(viewRoot);
  setActiveNav(kind);
  document.title = TITLES[kind] || TITLES.workbench;

  let controller;
  try {
    if (kind === 'workbench') controller = Workbench.mount(viewRoot, ctx, route);
    else if (kind === 'history') controller = History.mount(viewRoot, ctx, route);
    else controller = Settings.mount(viewRoot, ctx, route);
  } catch (err) {
    // 渲染异常兜底：不白屏，给出可读错误与刷新入口
    clear(viewRoot);
    const retry = el('button', { class: 'btn btn-secondary', type: 'button' }, '重新加载');
    retry.addEventListener('click', () => location.reload());
    viewRoot.append(
      el(
        'div',
        { class: 'boot-fatal' },
        el('h1', { class: 'empty-title' }, '页面加载出现异常'),
        el('p', { class: 'empty-desc' }, `请刷新页面重试；若问题持续存在，请检查本地服务是否正常运行。（${errorText(err)}）`),
        el('div', { class: 'empty-actions' }, retry)
      )
    );
    return;
  }
  current = { kind, controller };
  try {
    window.scrollTo(0, 0);
  } catch (err) {
    /* ignore */
  }
}

async function boot() {
  await fetchShell();
  window.addEventListener('hashchange', handleRoute);
  handleRoute();
}

boot();
