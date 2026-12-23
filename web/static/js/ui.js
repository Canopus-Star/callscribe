// 通用 UI 组件：状态徽章、演示徽章、引擎徽章、进度条、内联错误条、Toast、确认模态框。

import { el } from './dom.js';
import { iconElement } from './icons.js';
import { STATUS_LABEL, ENGINE_LABEL } from './format.js';

const STATUS_BADGE_CLASS = {
  queued: 'badge-queued',
  processing: 'badge-processing',
  completed: 'badge-completed',
  failed: 'badge-failed'
};

/**
 * 任务状态徽章（queued / processing / completed / failed）。
 */
export function statusBadge(status) {
  const label = STATUS_LABEL[status] || String(status || '未知');
  const cls = STATUS_BADGE_CLASS[status] || 'badge-neutral';
  return el(
    'span',
    { class: `badge badge-status ${cls}` },
    el('span', { class: 'badge-dot', 'aria-hidden': 'true' }),
    el('span', null, label)
  );
}

/**
 * 演示徽章（琥珀色「演示」，带 12px 感叹号图标）。
 */
export function demoBadge() {
  return el(
    'span',
    { class: 'badge badge-demo', title: '演示引擎生成内容，非真实语音识别结果' },
    iconElement('alert-triangle', 12),
    el('span', null, '演示')
  );
}

/**
 * 历史记录表格「引擎」列徽章：demo → 演示 / local → 本地 / cloud → 云端 / null → —。
 */
export function engineBadge(engineUsed) {
  if (engineUsed === 'demo') return el('span', { class: 'badge badge-demo' }, el('span', null, '演示'));
  if (engineUsed === 'local') return el('span', { class: 'badge badge-local' }, el('span', null, '本地'));
  if (engineUsed === 'cloud') return el('span', { class: 'badge badge-cloud' }, el('span', null, '云端'));
  return el('span', { class: 'muted-dash', title: engineUsed ? String(engineUsed) : '尚未解析引擎' }, '—');
}

/**
 * 引擎中文名（用于设置/详情待解析提示）。
 */
export function engineLabel(engine) {
  return ENGINE_LABEL[engine] || String(engine || '—');
}

/**
 * 进度条（role="progressbar"）。is_demo 任务使用琥珀色填充。
 * @param {{value?: number, demo?: boolean, queued?: boolean, large?: boolean, indeterminate?: boolean}} opts
 */
export function progressBar(opts = {}) {
  const { value = 0, demo = false, queued = false, large = false, indeterminate = false } = opts;
  const v = Math.max(0, Math.min(100, Math.round(Number(value) || 0)));
  const classes = ['progress'];
  if (large) classes.push('progress-lg');
  if (demo) classes.push('is-demo');
  if (queued) classes.push('is-queued');
  if (indeterminate) classes.push('is-indeterminate');
  const fill = el('div', { class: 'progress-fill' });
  fill.style.width = queued ? '0%' : `${v}%`;
  return el(
    'div',
    {
      class: classes.join(' '),
      role: 'progressbar',
      'aria-valuemin': '0',
      'aria-valuemax': '100',
      'aria-valuenow': String(v),
      'aria-label': '处理进度'
    },
    fill
  );
}

/**
 * 内联错误条（危险浅底 + 警告图标 + 可选「重试」文字按钮）。
 */
export function inlineErrorBar(message, onRetry, retryLabel = '重试') {
  const bar = el(
    'div',
    { class: 'inline-error', role: 'alert' },
    iconElement('alert-triangle', 16, 'inline-error-icon'),
    el('span', { class: 'inline-error-msg' }, String(message || '操作失败'))
  );
  if (typeof onRetry === 'function') {
    const btn = el('button', { class: 'link-btn inline-error-retry', type: 'button' }, retryLabel);
    btn.addEventListener('click', onRetry);
    bar.append(btn);
  }
  return bar;
}

/**
 * Toast 系统：右上角，最多同时 3 条，3500ms 自动消失，role="status"。
 */
export function createToasts(root) {
  const active = [];

  function dismiss(entry) {
    if (!entry || entry.closed) return;
    entry.closed = true;
    clearTimeout(entry.timer);
    entry.node.classList.add('is-leaving');
    setTimeout(() => {
      entry.node.remove();
      const idx = active.indexOf(entry);
      if (idx >= 0) active.splice(idx, 1);
    }, 180);
  }

  function show(message, type = 'info') {
    const node = el('div', { class: `toast toast-${type}`, role: 'status' });
    if (type === 'success') {
      node.append(iconElement('check-circle', 16, 'toast-icon toast-icon-success'));
    } else if (type === 'error') {
      node.append(iconElement('alert-triangle', 16, 'toast-icon toast-icon-error'));
    }
    node.append(el('div', { class: 'toast-msg' }, String(message)));
    root.append(node);
    const entry = { node, timer: null, closed: false };
    active.push(entry);
    let visible = active.filter((e) => !e.closed);
    while (visible.length > 3) {
      dismiss(visible[0]);
      visible = active.filter((e) => !e.closed);
    }
    entry.timer = setTimeout(() => dismiss(entry), 3500);
    return entry;
  }

  return {
    show,
    success: (message) => show(message, 'success'),
    error: (message) => show(message, 'error'),
    info: (message) => show(message, 'info'),
    clearAll() {
      for (const entry of active.slice()) dismiss(entry);
    }
  };
}

let modalSeq = 0;

/**
 * 确认模态框：返回 Promise<boolean>。遮罩点击 / Esc 关闭；自动聚焦并还原焦点。
 * @param {{title?: string, message?: string, confirmLabel?: string, cancelLabel?: string, danger?: boolean}} opts
 */
export function confirmDialog(opts = {}) {
  const {
    title = '确认操作',
    message = '',
    confirmLabel = '确定',
    cancelLabel = '取消',
    danger = false
  } = opts;

  return new Promise((resolve) => {
    const prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const root = document.getElementById('modal-root') || document.body;
    const titleId = `modal-title-${++modalSeq}`;

    const cancelBtn = el('button', { class: 'btn btn-secondary', type: 'button' }, cancelLabel);
    const confirmBtn = el('button', { class: `btn ${danger ? 'btn-danger' : 'btn-primary'}`, type: 'button' }, confirmLabel);
    const modal = el(
      'div',
      { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': titleId },
      el('h2', { class: 'modal-title', id: titleId }, title),
      message ? el('p', { class: 'modal-msg' }, message) : null,
      el('div', { class: 'modal-actions' }, cancelBtn, confirmBtn)
    );
    const overlay = el('div', { class: 'modal-overlay' }, modal);
    root.append(overlay);

    let done = false;
    function close(result) {
      if (done) return;
      done = true;
      document.removeEventListener('keydown', onKeydown, true);
      overlay.remove();
      if (prevFocus && document.contains(prevFocus)) {
        try {
          prevFocus.focus({ preventScroll: true });
        } catch (err) {
          /* ignore */
        }
      }
      resolve(result);
    }

    function onKeydown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close(false);
      } else if (e.key === 'Tab') {
        const focusables = [cancelBtn, confirmBtn];
        const idx = focusables.indexOf(document.activeElement);
        let next;
        if (e.shiftKey) next = idx <= 0 ? focusables.length - 1 : idx - 1;
        else next = idx === -1 || idx === focusables.length - 1 ? 0 : idx + 1;
        e.preventDefault();
        focusables[next].focus();
      }
    }

    overlay.addEventListener('mousedown', (e) => {
      if (e.target === overlay) close(false);
    });
    cancelBtn.addEventListener('click', () => close(false));
    confirmBtn.addEventListener('click', () => close(true));
    document.addEventListener('keydown', onKeydown, true);

    (danger ? cancelBtn : confirmBtn).focus();
  });
}
