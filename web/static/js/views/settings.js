// 设置视图：引擎状态 3 卡 + 4 组表单（转写引擎 / 云端 ASR / AI 摘要 / 上传与处理）。
// 保存仅提交发生变化的字段；api_key 仅在用户输入新值（提交新值）或点击清除（提交 ""）时携带。

import { el, clear } from '../dom.js';
import { iconElement } from '../icons.js';
import * as fmt from '../format.js';
import * as ui from '../ui.js';
import { errorText } from '../api.js';

const DEFAULT_FORM = {
  default_engine: 'auto',
  language: 'auto',
  local_model: 'small',
  cloud_asr: { base_url: '', model: 'whisper-1' },
  llm: { enabled: false, base_url: '', model: 'gpt-4o-mini' },
  max_upload_mb: '200'
};

const DEFAULT_OPTIONS = {
  language: ['auto', 'zh', 'en', 'ja', 'ko', 'yue'],
  local_model: ['tiny', 'base', 'small', 'medium', 'large-v3']
};

const ENGINE_OPTIONS = [
  { value: 'auto', name: '自动（推荐）', desc: '本地可用用本地 → 云端已配置用云端 → 否则使用演示引擎' },
  { value: 'local', name: '本地 faster-whisper', desc: '离线转写，需安装 faster-whisper 并准备模型' },
  { value: 'cloud', name: '云端 ASR', desc: '调用 OpenAI 兼容 /audio/transcriptions，需在下方填写配置' },
  { value: 'demo', name: '演示引擎', desc: '不进行真实语音识别，生成固定的演示数据，用于离线体验与测试' }
];

// PUT /api/settings 422 的 error.details[].field → 前端字段 key 与中文兜底文案。
// 后端字段名来源（逐项核对，不猜测）：
// - app/errors.py::_format_validation_details：pydantic loc 去掉 body 前缀后以 "." 连接 →
//   default_engine / language / local_model / max_upload_mb / cloud_asr.base_url /
//   cloud_asr.model / cloud_asr.api_key / llm.enabled / llm.base_url / llm.model / llm.api_key
// - app/services/settings_service.py::update_settings 传给 validate_base_url / validate_model /
//   validate_api_key 的 field 实参 → cloud_asr.base_url / cloud_asr.model / cloud_asr.api_key /
//   llm.base_url / llm.model / llm.api_key
// 未列入此表的字段（未知字段、cloud_asr / llm 整体对象错误、request 等）仍落到顶部错误条。
const SETTINGS_FIELD_ERROR_MAP = {
  'cloud_asr.base_url': { key: 'cloud_url', fallback: '请输入以 http:// 或 https:// 开头的地址（最多 300 个字符）' },
  'cloud_asr.model': { key: 'cloud_model', fallback: '模型名称需为 1–100 个字符' },
  'cloud_asr.api_key': { key: 'cloud_key', fallback: 'API Key 需为 1–512 个字符，且不能包含换行或控制字符' },
  'llm.enabled': { key: 'llm_enabled', fallback: 'AI 摘要启用状态不合法，请重新勾选后再保存' },
  'llm.base_url': { key: 'llm_url', fallback: '请输入以 http:// 或 https:// 开头的地址（最多 300 个字符）' },
  'llm.model': { key: 'llm_model', fallback: '模型名称需为 1–100 个字符' },
  'llm.api_key': { key: 'llm_key', fallback: 'API Key 需为 1–512 个字符，且不能包含换行或控制字符' },
  max_upload_mb: { key: 'max_upload', fallback: '请输入 1–1024 之间的整数' },
  default_engine: { key: 'default_engine', fallback: '请选择受支持的转写引擎' },
  language: { key: 'language', fallback: '请选择受支持的识别语言' },
  local_model: { key: 'local_model', fallback: '请选择受支持的本地模型' }
};

export function mount(root, ctx) {
  const state = {
    destroyed: false,
    loading: true,
    loaded: false,
    loadError: null,
    saving: false,
    saveError: null,
    snapshot: null,
    form: cloneForm(DEFAULT_FORM),
    key: { cloud: { input: '', mode: 'auto' }, llm: { input: '', mode: 'auto' } }
  };

  let refs = { inputs: {}, errors: {}, key: {}, radios: [], engineGrid: null };

  // ---------------------------------------------------------------------------
  // 页面骨架（标题行按钮常驻）
  // ---------------------------------------------------------------------------
  const resetBtn = el('button', { class: 'btn btn-secondary', type: 'button', title: '把表单重置为内置默认值（需点击保存后生效）' }, '恢复默认');
  const saveBtn = el('button', { class: 'btn btn-primary', type: 'button' }, el('span', null, '保存设置'));
  resetBtn.disabled = true;
  saveBtn.disabled = true;

  const pageHead = el(
    'div',
    { class: 'page-head' },
    el(
      'div',
      { class: 'page-head-left' },
      el('h1', { class: 'page-title' }, '设置'),
      el('p', { class: 'page-sub' }, '配置转写引擎、摘要服务与上传限制')
    ),
    el('div', { class: 'page-head-actions' }, resetBtn, saveBtn)
  );

  const topErrorSlot = el('div', { class: 'settings-top-error' });
  const contentSlot = el('div', { class: 'settings-content' });
  const page = el('div', { class: 'settings-page' }, pageHead, topErrorSlot, contentSlot);
  root.append(page);

  resetBtn.addEventListener('click', onReset);
  saveBtn.addEventListener('click', onSave);

  // ---------------------------------------------------------------------------
  // 快照 / 表单工具
  // ---------------------------------------------------------------------------
  function cloneForm(f) {
    return {
      default_engine: f.default_engine,
      language: f.language,
      local_model: f.local_model,
      cloud_asr: { base_url: f.cloud_asr.base_url, model: f.cloud_asr.model },
      llm: { enabled: f.llm.enabled, base_url: f.llm.base_url, model: f.llm.model },
      max_upload_mb: String(f.max_upload_mb)
    };
  }

  function defaultForm() {
    return cloneForm(DEFAULT_FORM);
  }

  function normUrl(value) {
    return String(value || '').trim().replace(/\/+$/, '');
  }

  function normalizeSnapshot(data) {
    const d = data && typeof data === 'object' ? data : {};
    const ca = d.cloud_asr && typeof d.cloud_asr === 'object' ? d.cloud_asr : {};
    const llm = d.llm && typeof d.llm === 'object' ? d.llm : {};
    const mb = Number(d.max_upload_mb);
    return {
      default_engine: d.default_engine || 'auto',
      language: d.language || 'auto',
      local_model: d.local_model || 'small',
      cloud_asr: {
        base_url: normUrl(ca.base_url),
        model: String(ca.model || ''),
        api_key_set: Boolean(ca.api_key_set),
        api_key_masked: ca.api_key_masked || null
      },
      llm: {
        enabled: Boolean(llm.enabled),
        base_url: normUrl(llm.base_url),
        model: String(llm.model || ''),
        api_key_set: Boolean(llm.api_key_set),
        api_key_masked: llm.api_key_masked || null
      },
      max_upload_mb: Number.isFinite(mb) ? mb : 200,
      engine_status: d.engine_status && typeof d.engine_status === 'object' ? d.engine_status : {},
      options: d.options && typeof d.options === 'object' ? d.options : {},
      updated_at: d.updated_at || null
    };
  }

  function formFromSnapshot(s) {
    return {
      default_engine: s.default_engine,
      language: s.language,
      local_model: s.local_model,
      cloud_asr: { base_url: s.cloud_asr.base_url, model: s.cloud_asr.model },
      llm: { enabled: s.llm.enabled, base_url: s.llm.base_url, model: s.llm.model },
      max_upload_mb: String(s.max_upload_mb)
    };
  }

  function secKey(kind) {
    return kind === 'cloud' ? 'cloud_asr' : 'llm';
  }

  function snapSection(kind) {
    return state.snapshot[secKey(kind)];
  }

  function formSection(kind) {
    return kind === 'cloud' ? state.form.cloud_asr : state.form.llm;
  }

  // 有效 key 动作：'set'（输入了新值）> 'clear'（点击清除且输入框为空）> 'keep'
  function keyAction(kind) {
    const k = state.key[kind];
    if (String(k.input || '').trim() !== '') return 'set';
    if (k.mode === 'clear') return 'clear';
    return 'keep';
  }

  // ---------------------------------------------------------------------------
  // 校验 / 脏判断 / 请求体
  // ---------------------------------------------------------------------------
  function validate() {
    const errs = [];
    const add = (key, message) => errs.push({ key, message });
    const f = state.form;

    // 与后端 app/services/settings_service.py::validate_base_url 对齐：
    // trim 后为空 → 合法；须以 http:// 或 https:// 开头；去掉全部尾部 "/" 后仍须以
    // http:// 或 https:// 开头（拦截 "http://"、"https://"、"http:///" 等）；
    // 去尾后长度 ≤ 300 且不含换行/控制字符。
    const checkUrl = (key, raw) => {
      const v = String(raw || '').trim();
      if (v === '') return;
      const prefixErr = '请输入以 http:// 或 https:// 开头的地址';
      if (!/^https?:\/\//.test(v)) {
        add(key, prefixErr);
        return;
      }
      const stripped = v.replace(/\/+$/, '');
      if (!/^https?:\/\//.test(stripped)) {
        add(key, prefixErr);
        return;
      }
      if (stripped.length > 300) {
        add(key, '地址过长（最多 300 个字符）');
        return;
      }
      if (/[\u0000-\u001F\u007F]/.test(stripped)) add(key, '地址不能包含换行或控制字符');
    };
    checkUrl('cloud_url', f.cloud_asr.base_url);
    checkUrl('llm_url', f.llm.base_url);

    const checkModel = (key, raw) => {
      const v = String(raw || '').trim();
      if (!v) add(key, '请填写模型名称');
      else if (v.length > 100) add(key, '模型名称不能超过 100 个字符');
    };
    checkModel('cloud_model', f.cloud_asr.model);
    checkModel('llm_model', f.llm.model);

    const mbRaw = String(f.max_upload_mb == null ? '' : f.max_upload_mb).trim();
    if (!/^\d+$/.test(mbRaw)) add('max_upload', '请输入 1–1024 之间的整数');
    else {
      const n = Number(mbRaw);
      if (n < 1 || n > 1024) add('max_upload', '请输入 1–1024 之间的整数');
    }

    for (const kind of ['cloud', 'llm']) {
      if (keyAction(kind) === 'set') {
        const v = state.key[kind].input.trim();
        if (/[\u0000-\u001F\u007F]/.test(v)) add(`${kind}_key`, 'API Key 不能包含换行或控制字符');
        else if (v.length > 512) add(`${kind}_key`, 'API Key 过长（最多 512 个字符）');
      }
    }
    return errs;
  }

  function computeDirty() {
    const snap = state.snapshot;
    if (!snap) return false;
    const f = state.form;
    if (f.default_engine !== snap.default_engine) return true;
    if (f.language !== snap.language) return true;
    if (f.local_model !== snap.local_model) return true;
    if (String(f.max_upload_mb).trim() !== String(snap.max_upload_mb)) return true;
    if (normUrl(f.cloud_asr.base_url) !== snap.cloud_asr.base_url) return true;
    if (String(f.cloud_asr.model).trim() !== snap.cloud_asr.model) return true;
    if (keyAction('cloud') !== 'keep') return true;
    if (Boolean(f.llm.enabled) !== Boolean(snap.llm.enabled)) return true;
    if (normUrl(f.llm.base_url) !== snap.llm.base_url) return true;
    if (String(f.llm.model).trim() !== snap.llm.model) return true;
    if (keyAction('llm') !== 'keep') return true;
    return false;
  }

  function buildPatch() {
    const snap = state.snapshot;
    const f = state.form;
    const patch = {};
    if (f.default_engine !== snap.default_engine) patch.default_engine = f.default_engine;
    if (f.language !== snap.language) patch.language = f.language;
    if (f.local_model !== snap.local_model) patch.local_model = f.local_model;
    const mbRaw = String(f.max_upload_mb).trim();
    if (mbRaw !== String(snap.max_upload_mb)) patch.max_upload_mb = Number(mbRaw);

    const cloud = {};
    const cUrl = normUrl(f.cloud_asr.base_url);
    if (cUrl !== snap.cloud_asr.base_url) cloud.base_url = cUrl;
    const cModel = String(f.cloud_asr.model).trim();
    if (cModel !== snap.cloud_asr.model) cloud.model = cModel;
    const cAct = keyAction('cloud');
    if (cAct === 'set') cloud.api_key = state.key.cloud.input.trim();
    else if (cAct === 'clear') cloud.api_key = '';
    if (Object.keys(cloud).length) patch.cloud_asr = cloud;

    const llm = {};
    if (Boolean(f.llm.enabled) !== Boolean(snap.llm.enabled)) llm.enabled = Boolean(f.llm.enabled);
    const lUrl = normUrl(f.llm.base_url);
    if (lUrl !== snap.llm.base_url) llm.base_url = lUrl;
    const lModel = String(f.llm.model).trim();
    if (lModel !== snap.llm.model) llm.model = lModel;
    const lAct = keyAction('llm');
    if (lAct === 'set') llm.api_key = state.key.llm.input.trim();
    else if (lAct === 'clear') llm.api_key = '';
    if (Object.keys(llm).length) patch.llm = llm;

    return patch;
  }

  // ---------------------------------------------------------------------------
  // 字段错误
  // ---------------------------------------------------------------------------
  function fieldInput(key) {
    if (key === 'cloud_key') return refs.key.cloud ? refs.key.cloud.input : null;
    if (key === 'llm_key') return refs.key.llm ? refs.key.llm.input : null;
    if (key === 'default_engine') {
      const radios = refs.radios || [];
      return radios.find((r) => r.checked) || radios[0] || null;
    }
    return refs.inputs[key] || null;
  }

  function setFieldError(key, message) {
    const input = fieldInput(key);
    const errEl = refs.errors[key];
    if (input) input.classList.add('is-error');
    if (errEl) {
      errEl.textContent = message;
      errEl.hidden = false;
    }
  }

  function clearFieldError(key) {
    const input = fieldInput(key);
    const errEl = refs.errors[key];
    if (input) input.classList.remove('is-error');
    if (errEl) {
      errEl.textContent = '';
      errEl.hidden = true;
    }
  }

  function clearAllFieldErrors() {
    for (const key of Object.keys(refs.errors)) clearFieldError(key);
  }

  function firstFieldErrorKey() {
    for (const key of Object.keys(refs.errors)) {
      const errEl = refs.errors[key];
      if (errEl && !errEl.hidden) return key;
    }
    return null;
  }

  // 后端业务校验（validate_base_url 等）的 reason 已是面向用户的中文短句，可直接内联展示；
  // pydantic 默认的英文提示（如 "Input should be ..."）改用字段级中文兜底文案。
  function fieldErrorText(reason, fallback) {
    const r = typeof reason === 'string' ? reason.trim() : '';
    if (r && r.length <= 120 && /[\u4e00-\u9fff]/.test(r)) return r;
    return fallback;
  }

  // 把 422 error.details（[{field, reason}]）映射为对应输入框下方的字段级内联错误；
  // 返回无法映射的条目（调用方据此决定是否保留顶部「保存失败：…」错误条）。
  function applyServerFieldErrors(details) {
    const unmapped = [];
    if (!Array.isArray(details)) return unmapped;
    const seen = new Set();
    for (const item of details) {
      if (!item || typeof item !== 'object') continue;
      const field = typeof item.field === 'string' ? item.field : '';
      const hit = Object.prototype.hasOwnProperty.call(SETTINGS_FIELD_ERROR_MAP, field)
        ? SETTINGS_FIELD_ERROR_MAP[field]
        : null;
      if (!hit || !refs.errors[hit.key]) {
        unmapped.push(item);
        continue;
      }
      if (seen.has(hit.key)) continue;
      seen.add(hit.key);
      setFieldError(hit.key, fieldErrorText(item.reason, hit.fallback));
    }
    return unmapped;
  }

  // ---------------------------------------------------------------------------
  // 动态 UI 状态
  // ---------------------------------------------------------------------------
  function renderTopError() {
    clear(topErrorSlot);
    if (!state.saveError) return;
    topErrorSlot.append(
      el(
        'div',
        { class: 'inline-error', role: 'alert' },
        iconElement('alert-triangle', 16, 'inline-error-icon'),
        el('span', { class: 'inline-error-msg' }, `保存失败：${state.saveError}`)
      )
    );
  }

  function updateButtons() {
    const editable = state.loaded && !state.saving;
    resetBtn.disabled = !editable;
    saveBtn.disabled = !editable || !computeDirty();
    clear(saveBtn);
    if (state.saving) {
      saveBtn.append(iconElement('loader', 16), el('span', null, '保存中…'));
    } else {
      saveBtn.append(el('span', null, '保存设置'));
    }
  }

  function onFormEdited() {
    if (state.saveError) {
      state.saveError = null;
      renderTopError();
    }
    updateButtons();
  }

  function updateKeyStatus(kind) {
    const r = refs.key[kind];
    if (!r || !state.snapshot) return;
    const snap = snapSection(kind);
    const act = keyAction(kind);
    r.statusLine.classList.remove('is-clear', 'is-set');
    if (act === 'clear') {
      r.statusLine.classList.add('is-clear');
      r.statusText.textContent = '保存后将清除已保存的 Key';
      r.actionBtn.hidden = false;
      r.actionBtn.textContent = '撤销';
      r.actionBtn.dataset.mode = 'undo';
    } else if (act === 'set') {
      r.statusLine.classList.add('is-set');
      r.statusText.textContent = snap.api_key_set ? '已输入新的 Key，保存后替换已保存的 Key' : '已输入新的 Key，保存后生效';
      r.actionBtn.hidden = true;
      r.actionBtn.textContent = '';
      r.actionBtn.dataset.mode = '';
    } else if (snap.api_key_set) {
      r.statusText.textContent = `当前：已配置（${snap.api_key_masked || '****'}）`;
      r.actionBtn.hidden = false;
      r.actionBtn.textContent = '清除';
      r.actionBtn.dataset.mode = 'clear';
    } else {
      r.statusText.textContent = '当前：尚未配置 API Key';
      r.actionBtn.hidden = true;
      r.actionBtn.textContent = '';
      r.actionBtn.dataset.mode = '';
    }
    r.input.placeholder = snap.api_key_set
      ? `已保存：${snap.api_key_masked || '****'}，留空则保持不变`
      : '请输入 API Key';
  }

  function updateDynamic() {
    updateKeyStatus('cloud');
    updateKeyStatus('llm');
    updateButtons();
  }

  function syncInputsFromForm() {
    const f = state.form;
    for (const r of refs.radios || []) r.checked = r.value === f.default_engine;
    if (refs.inputs.language) refs.inputs.language.value = f.language;
    if (refs.inputs.local_model) refs.inputs.local_model.value = f.local_model;
    if (refs.inputs.cloud_url) refs.inputs.cloud_url.value = f.cloud_asr.base_url;
    if (refs.inputs.cloud_model) refs.inputs.cloud_model.value = f.cloud_asr.model;
    if (refs.inputs.llm_enabled) refs.inputs.llm_enabled.checked = Boolean(f.llm.enabled);
    if (refs.inputs.llm_url) refs.inputs.llm_url.value = f.llm.base_url;
    if (refs.inputs.llm_model) refs.inputs.llm_model.value = f.llm.model;
    if (refs.inputs.max_upload) refs.inputs.max_upload.value = String(f.max_upload_mb);
  }

  // ---------------------------------------------------------------------------
  // 内容构建
  // ---------------------------------------------------------------------------
  function buildSkeleton() {
    return el(
      'div',
      { class: 'settings-skeleton', 'aria-hidden': 'true' },
      el(
        'div',
        { class: 'engine-status' },
        [0, 1, 2].map(() => el('div', { class: 'skeleton sk-eng' }))
      ),
      el('div', { class: 'skeleton sk-form' }),
      el('div', { class: 'skeleton sk-form' })
    );
  }

  function renderContent() {
    clear(contentSlot);
    refs = { inputs: {}, errors: {}, key: {}, radios: [], engineGrid: null };
    if (state.loaded) return; // 已加载内容由 buildLoadedContent 负责
    if (state.loadError) {
      contentSlot.append(
        el(
          'div',
          { class: 'card settings-load-error' },
          ui.inlineErrorBar(`加载设置失败：${state.loadError}`, () => {
            load();
          })
        )
      );
      return;
    }
    contentSlot.append(buildSkeleton());
  }

  function langOptions() {
    const opts = state.snapshot && state.snapshot.options ? state.snapshot.options : {};
    const list = Array.isArray(opts.language) && opts.language.length ? opts.language : DEFAULT_OPTIONS.language;
    return list.map((v) => [v, fmt.LANGUAGE_LABEL[v] || String(v)]);
  }

  function modelOptions() {
    const opts = state.snapshot && state.snapshot.options ? state.snapshot.options : {};
    const list = Array.isArray(opts.local_model) && opts.local_model.length ? opts.local_model : DEFAULT_OPTIONS.local_model;
    return list.map((v) => [v, fmt.LOCAL_MODEL_LABEL[v] || String(v)]);
  }

  function formRow(label, control, opts = {}) {
    let labelNode;
    if (opts.forId) labelNode = el('label', { class: 'form-label', for: opts.forId }, label);
    else labelNode = el('div', { class: 'form-label' }, label);
    const col = el('div', { class: 'form-col' }, control);
    if (opts.desc) col.append(el('div', { class: 'form-desc' }, opts.desc));
    return el('div', { class: 'form-row' }, labelNode, col);
  }

  function cardShell(id, iconName, title, rows) {
    return el(
      'section',
      { class: 'card form-card', 'aria-labelledby': id },
      el('h2', { class: 'form-card-title', id }, iconElement(iconName, 18), el('span', null, title)),
      rows
    );
  }

  function wrapSelect(sel) {
    return el('span', { class: 'select-wrap' }, sel, iconElement('chevron-down', 14, 'select-arrow'));
  }

  function buildSelect(id, options, value, onChange, ariaLabel) {
    const sel = el('select', { class: 'select', id, 'aria-label': ariaLabel });
    for (const [val, text] of options) sel.append(el('option', { value: val }, text));
    sel.value = value;
    sel.addEventListener('change', () => {
      onChange(sel.value);
      onFormEdited();
    });
    return sel;
  }

  function textInputField(errorKey, id, value, opts, onValue) {
    const input = el('input', {
      class: 'input',
      id,
      type: opts.type || 'text',
      placeholder: opts.placeholder || null,
      maxlength: opts.maxlength ? String(opts.maxlength) : null,
      inputmode: opts.inputmode || null,
      autocomplete: 'off',
      spellcheck: 'false'
    });
    input.value = value;
    const errorEl = el('div', { class: 'field-error', hidden: true });
    refs.inputs[errorKey] = input;
    refs.errors[errorKey] = errorEl;
    input.addEventListener('input', () => {
      onValue(input.value);
      clearFieldError(errorKey);
      onFormEdited();
    });
    return el('div', { class: 'field' }, input, errorEl);
  }

  function buildKeyField(kind, id) {
    const input = el('input', {
      class: 'input',
      id,
      type: 'password',
      autocomplete: 'new-password',
      spellcheck: 'false',
      maxlength: '512',
      'aria-label': `${kind === 'cloud' ? '云端 ASR' : 'AI 摘要'} API Key`
    });
    input.value = '';
    const statusText = el('span', { class: 'key-status-text' });
    const actionBtn = el('button', { class: 'link-btn key-action', type: 'button', hidden: true });
    const statusLine = el('div', { class: 'key-status' }, statusText, actionBtn);
    const errorEl = el('div', { class: 'field-error', hidden: true });
    refs.key[kind] = { input, statusLine, statusText, actionBtn, errorEl };
    refs.errors[`${kind}_key`] = errorEl;

    input.addEventListener('input', () => {
      state.key[kind].input = input.value;
      clearFieldError(`${kind}_key`);
      onFormEdited();
      updateKeyStatus(kind);
    });
    actionBtn.addEventListener('click', () => {
      const mode = actionBtn.dataset.mode;
      state.key[kind].input = '';
      input.value = '';
      state.key[kind].mode = mode === 'clear' ? 'clear' : 'auto';
      clearFieldError(`${kind}_key`);
      onFormEdited();
      updateKeyStatus(kind);
    });
    return el('div', { class: 'key-block' }, input, statusLine, errorEl);
  }

  function buildEngineStatusCards() {
    const grid = el('div', { class: 'engine-status', role: 'list', 'aria-label': '引擎状态' });
    const es = (state.snapshot && state.snapshot.engine_status) || {};
    const defs = [
      { key: 'local', name: '本地 faster-whisper', icon: 'cpu' },
      { key: 'cloud', name: '云端 ASR', icon: 'server' },
      { key: 'demo', name: '演示引擎', icon: 'flask' }
    ];
    for (const def of defs) {
      const st = es[def.key] && typeof es[def.key] === 'object' ? es[def.key] : { available: false, reason: null, message: '', hint: null };
      let badge;
      if (st.available === true) {
        badge = el('span', { class: 'badge badge-completed' }, el('span', { class: 'badge-dot', 'aria-hidden': 'true' }), el('span', null, '可用'));
      } else if (def.key === 'cloud' && st.reason === 'NOT_CONFIGURED') {
        badge = el('span', { class: 'badge badge-neutral' }, el('span', null, '未配置'));
      } else {
        badge = el('span', { class: 'badge badge-failed' }, el('span', { class: 'badge-dot', 'aria-hidden': 'true' }), el('span', null, '不可用'));
      }
      const msg = def.key === 'demo' ? '离线可用；生成演示数据，非真实语音识别结果' : st.message || `${def.name} 状态未知`;
      const card = el(
        'div',
        { class: 'engine-card', role: 'listitem' },
        el(
          'div',
          { class: 'engine-card-head' },
          el('div', { class: 'engine-name' }, iconElement(def.icon, 16, 'engine-ico'), el('span', null, def.name)),
          badge
        ),
        el('p', { class: 'engine-msg' }, msg)
      );
      if (st.available !== true && st.hint) {
        card.append(el('pre', { class: 'engine-hint' }, String(st.hint)));
      }
      grid.append(card);
    }
    return grid;
  }

  function renderEngineStatus() {
    if (!refs.engineGrid) return;
    const fresh = buildEngineStatusCards();
    clear(refs.engineGrid);
    while (fresh.firstChild) refs.engineGrid.append(fresh.firstChild);
  }

  function buildEngineCard() {
    const group = el('div', { class: 'radio-group', role: 'radiogroup', 'aria-label': '默认引擎' });
    const engineErrEl = el('div', { class: 'field-error', hidden: true });
    refs.errors.default_engine = engineErrEl;
    refs.radios = [];
    for (const opt of ENGINE_OPTIONS) {
      const id = `set-engine-${opt.value}`;
      const input = el('input', { type: 'radio', name: 'default_engine', value: opt.value, id });
      input.checked = state.form.default_engine === opt.value;
      input.addEventListener('change', () => {
        if (!input.checked) return;
        state.form.default_engine = opt.value;
        clearFieldError('default_engine');
        onFormEdited();
      });
      refs.radios.push(input);
      group.append(
        el(
          'label',
          { class: 'radio-opt', for: id },
          input,
          el(
            'span',
            { class: 'radio-body' },
            el('span', { class: 'radio-name' }, opt.name),
            el('span', { class: 'radio-desc' }, opt.desc)
          )
        )
      );
    }

    const langSel = buildSelect(
      'set-language',
      langOptions(),
      state.form.language,
      (v) => {
        state.form.language = v;
        clearFieldError('language');
      },
      '默认识别语言'
    );
    refs.inputs.language = langSel;
    const langErrEl = el('div', { class: 'field-error', hidden: true });
    refs.errors.language = langErrEl;

    const modelSel = buildSelect(
      'set-local-model',
      modelOptions(),
      state.form.local_model,
      (v) => {
        state.form.local_model = v;
        clearFieldError('local_model');
      },
      '本地模型'
    );
    refs.inputs.local_model = modelSel;
    const modelErrEl = el('div', { class: 'field-error', hidden: true });
    refs.errors.local_model = modelErrEl;

    return cardShell('sec-engine', 'sliders', '转写引擎', [
      formRow('默认引擎', el('div', { class: 'field' }, group, engineErrEl), {
        desc: '「自动」= 本地可用用本地 → 云端已配置用云端 → 否则使用演示引擎；显式指定不可用的引擎时任务会失败，不会静默回退到演示引擎。'
      }),
      formRow('识别语言', el('div', { class: 'field' }, wrapSelect(langSel), langErrEl), { forId: 'set-language' }),
      formRow('本地模型', el('div', { class: 'field' }, wrapSelect(modelSel), modelErrEl), {
        forId: 'set-local-model',
        desc: '仅本地引擎使用；模型需提前下载到 data/models/<名称>/ 目录后重启服务。'
      })
    ]);
  }

  function buildCloudCard() {
    const baseUrlNode = textInputField(
      'cloud_url',
      'set-cloud-base-url',
      state.form.cloud_asr.base_url,
      { type: 'url', inputmode: 'url', placeholder: 'https://api.example.com/v1', maxlength: 400 },
      (v) => {
        state.form.cloud_asr.base_url = v;
      }
    );
    const keyNode = buildKeyField('cloud', 'set-cloud-api-key');
    const modelNode = textInputField(
      'cloud_model',
      'set-cloud-model',
      state.form.cloud_asr.model,
      { placeholder: 'whisper-1', maxlength: 100 },
      (v) => {
        state.form.cloud_asr.model = v;
      }
    );
    return cardShell('sec-cloud', 'server', '云端 ASR（OpenAI 兼容）', [
      formRow('Base URL', baseUrlNode, {
        forId: 'set-cloud-base-url',
        desc: 'OpenAI 兼容服务的地址，例如 https://api.example.com/v1；留空表示不使用云端 ASR。'
      }),
      formRow('API Key', keyNode, { forId: 'set-cloud-api-key' }),
      formRow('模型', modelNode, { forId: 'set-cloud-model', desc: '云端语音识别模型名，例如 whisper-1。' })
    ]);
  }

  function buildLlmCard() {
    const enabledInput = el('input', { type: 'checkbox', id: 'set-llm-enabled' });
    enabledInput.checked = Boolean(state.form.llm.enabled);
    enabledInput.addEventListener('change', () => {
      state.form.llm.enabled = enabledInput.checked;
      clearFieldError('llm_enabled');
      onFormEdited();
    });
    refs.inputs.llm_enabled = enabledInput;
    const enabledErrEl = el('div', { class: 'field-error', hidden: true });
    refs.errors.llm_enabled = enabledErrEl;
    const enabledNode = el(
      'div',
      { class: 'field' },
      el('label', { class: 'check-opt', for: 'set-llm-enabled' }, enabledInput, el('span', null, '启用 AI 摘要')),
      enabledErrEl
    );

    const baseUrlNode = textInputField(
      'llm_url',
      'set-llm-base-url',
      state.form.llm.base_url,
      { type: 'url', inputmode: 'url', placeholder: 'https://api.example.com/v1', maxlength: 400 },
      (v) => {
        state.form.llm.base_url = v;
      }
    );
    const keyNode = buildKeyField('llm', 'set-llm-api-key');
    const modelNode = textInputField(
      'llm_model',
      'set-llm-model',
      state.form.llm.model,
      { placeholder: 'gpt-4o-mini', maxlength: 100 },
      (v) => {
        state.form.llm.model = v;
      }
    );

    return cardShell('sec-llm', 'sparkles', 'AI 摘要（OpenAI 兼容 /chat/completions）', [
      formRow('启用状态', enabledNode, {
        desc: '关闭时始终使用规则摘要；开启后若调用失败会自动回退规则摘要，并在摘要卡上标注回退原因。'
      }),
      formRow('Base URL', baseUrlNode, {
        forId: 'set-llm-base-url',
        desc: 'OpenAI 兼容服务的地址，例如 https://api.example.com/v1；留空表示不使用 AI 摘要。'
      }),
      formRow('API Key', keyNode, { forId: 'set-llm-api-key' }),
      formRow('模型', modelNode, { forId: 'set-llm-model', desc: '对话模型名，例如 gpt-4o-mini。' })
    ]);
  }

  function buildUploadCard() {
    const input = el('input', {
      class: 'input input-mb',
      id: 'set-max-upload',
      type: 'number',
      min: '1',
      max: '1024',
      step: '1',
      inputmode: 'numeric'
    });
    input.value = String(state.form.max_upload_mb);
    const errorEl = el('div', { class: 'field-error', hidden: true });
    refs.inputs.max_upload = input;
    refs.errors.max_upload = errorEl;
    input.addEventListener('input', () => {
      state.form.max_upload_mb = input.value;
      clearFieldError('max_upload');
      onFormEdited();
    });
    const node = el(
      'div',
      { class: 'field' },
      el('div', { class: 'inline-field' }, input, el('span', { class: 'inline-unit' }, 'MB')),
      errorEl
    );
    return cardShell('sec-upload', 'upload', '上传与处理', [
      formRow('单文件大小上限', node, {
        forId: 'set-max-upload',
        desc: '超过上限的文件将被拒绝上传（HTTP 413），允许范围 1–1024 MB。'
      })
    ]);
  }

  function buildLoadedContent() {
    clear(contentSlot);
    refs = { inputs: {}, errors: {}, key: {}, radios: [], engineGrid: null };
    const engineGrid = el('div', { class: 'engine-status', role: 'list', 'aria-label': '引擎状态' });
    refs.engineGrid = engineGrid;
    const cards = buildEngineStatusCards();
    while (cards.firstChild) engineGrid.append(cards.firstChild);

    const forms = el(
      'div',
      { class: 'settings-forms' },
      buildEngineCard(),
      buildCloudCard(),
      buildLlmCard(),
      buildUploadCard()
    );
    contentSlot.append(engineGrid, forms);

    refs.key.cloud.input.value = '';
    refs.key.llm.input.value = '';
    syncInputsFromForm();
    updateDynamic();
  }

  // ---------------------------------------------------------------------------
  // 加载
  // ---------------------------------------------------------------------------
  async function load() {
    state.loading = true;
    state.loaded = false;
    state.loadError = null;
    state.saveError = null;
    clear(topErrorSlot);
    renderContent();
    updateButtons();
    try {
      const data = await ctx.api.getSettings();
      if (state.destroyed) return;
      state.snapshot = normalizeSnapshot(data);
      state.form = formFromSnapshot(state.snapshot);
      state.key = { cloud: { input: '', mode: 'auto' }, llm: { input: '', mode: 'auto' } };
      state.loaded = true;
      state.loading = false;
      state.loadError = null;
      state.saveError = null;
      state.saving = false;
      buildLoadedContent();
    } catch (err) {
      if (state.destroyed) return;
      state.loading = false;
      state.loaded = false;
      state.loadError = errorText(err);
      renderContent();
      updateButtons();
    }
  }

  // ---------------------------------------------------------------------------
  // 操作：恢复默认 / 保存
  // ---------------------------------------------------------------------------
  function onReset() {
    if (!state.loaded || state.saving) return;
    state.form = defaultForm();
    state.key = { cloud: { input: '', mode: 'auto' }, llm: { input: '', mode: 'auto' } };
    state.saveError = null;
    clearAllFieldErrors();
    renderTopError();
    syncInputsFromForm();
    refs.key.cloud.input.value = '';
    refs.key.llm.input.value = '';
    updateDynamic();
    ctx.toast.info('已恢复为默认值，点击保存后生效');
  }

  async function onSave() {
    if (!state.loaded || state.saving) return;
    clearAllFieldErrors();
    state.saveError = null;
    renderTopError();

    const errs = validate();
    if (errs.length) {
      for (const e of errs) setFieldError(e.key, e.message);
      const first = fieldInput(errs[0].key);
      if (first) {
        first.focus();
        try {
          first.scrollIntoView({ block: 'center' });
        } catch (err) {
          /* ignore */
        }
      }
      return;
    }

    const patch = buildPatch();
    if (!Object.keys(patch).length) {
      updateButtons();
      return;
    }

    state.saving = true;
    updateButtons();
    try {
      const resp = await ctx.api.putSettings(patch);
      if (state.destroyed) return;
      state.saving = false;
      state.saveError = null;
      state.snapshot = normalizeSnapshot(resp);
      state.form = formFromSnapshot(state.snapshot);
      state.key = { cloud: { input: '', mode: 'auto' }, llm: { input: '', mode: 'auto' } };
      clearAllFieldErrors();
      syncInputsFromForm();
      refs.key.cloud.input.value = '';
      refs.key.llm.input.value = '';
      renderEngineStatus();
      renderTopError();
      updateDynamic();
      ctx.toast.success('设置已保存');
      ctx.onSettingsSaved(resp);
    } catch (err) {
      if (state.destroyed) return;
      state.saving = false;
      const message = errorText(err);
      // 422 且 details 为字段数组：映射到对应输入框下方；无法映射的字段仍落顶部错误条
      let allMapped = false;
      if (err && err.status === 422 && Array.isArray(err.details) && err.details.length > 0) {
        const unmapped = applyServerFieldErrors(err.details);
        allMapped = unmapped.length === 0 && firstFieldErrorKey() !== null;
      }
      state.saveError = allMapped ? null : message;
      renderTopError();
      updateButtons();
      if (allMapped) {
        const first = fieldInput(firstFieldErrorKey());
        if (first) {
          first.focus();
          try {
            first.scrollIntoView({ block: 'center' });
          } catch (e) {
            /* ignore */
          }
        }
      }
      ctx.toast.error(`保存失败：${message}`);
    }
  }

  // ---------------------------------------------------------------------------
  // 启动
  // ---------------------------------------------------------------------------
  renderContent();
  updateButtons();
  load();

  return {
    update() {
      /* 设置页没有子路由 */
    },
    isDirty() {
      return state.loaded && computeDirty();
    },
    onShellUpdate() {
      /* 无需响应顶栏状态变化 */
    },
    destroy() {
      state.destroyed = true;
    }
  };
}
