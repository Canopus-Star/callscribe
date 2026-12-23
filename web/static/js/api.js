// CallScribe API 封装（API.md）：
// - 全部使用同源相对路径 /api/...
// - 统一错误体 { error: { code, message, details } }，网络失败统一文案
// - 所有 GET 不使用浏览器缓存（cache: 'no-store'）

export const NETWORK_ERROR_MESSAGE = '无法连接本地服务，请确认 CallScribe 正在运行';
export const UPLOAD_NETWORK_ERROR_MESSAGE = '上传失败，请检查服务是否运行';

export class ApiError extends Error {
  constructor(message, { code = 'UNKNOWN', status = 0, details = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

function parseErrorBody(data, status) {
  const e = data && typeof data === 'object' ? data.error : null;
  if (e && typeof e === 'object') {
    const message = typeof e.message === 'string' && e.message.trim() ? e.message : `请求失败（HTTP ${status}）`;
    return new ApiError(message, {
      code: typeof e.code === 'string' ? e.code : 'UNKNOWN',
      status,
      details: e.details === undefined ? null : e.details
    });
  }
  return new ApiError(`请求失败（HTTP ${status}）`, { code: 'UNKNOWN', status });
}

/**
 * 统一的 fetch 请求封装。
 * @param {string} path 同源路径
 * @param {{method?: string, body?: any, timeoutMs?: number}} options
 */
async function request(path, options = {}) {
  const { method = 'GET', body, timeoutMs = 0 } = options;
  const controller = new AbortController();
  let timer = null;
  if (timeoutMs > 0) {
    timer = setTimeout(() => controller.abort(), timeoutMs);
  }
  const init = {
    method,
    cache: 'no-store',
    signal: controller.signal,
    headers: { Accept: 'application/json' }
  };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }

  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    throw new ApiError(NETWORK_ERROR_MESSAGE, { code: 'NETWORK', status: 0 });
  } finally {
    if (timer) clearTimeout(timer);
  }

  let data = null;
  let text = '';
  try {
    text = await res.text();
  } catch (err) {
    text = '';
  }
  if (text) {
    try {
      data = JSON.parse(text);
    } catch (err) {
      data = null;
    }
  }
  if (!res.ok) {
    throw parseErrorBody(data, res.status);
  }
  return data;
}

/**
 * 上传单个音频文件并创建任务（POST /api/jobs，multipart）。
 * 使用 XMLHttpRequest 以获得上传进度；错误解析与 fetch 路径保持一致。
 * @param {File} file
 * @param {{engine?: string, language?: string, title?: string}} opts
 * @param {{onProgress?: (loaded: number, total: number) => void}} handlers
 * @returns {Promise<object>} JobDetail（202）
 */
export function createJob(file, opts = {}, handlers = {}) {
  const { onProgress } = handlers;
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append('file', file, file.name);
    if (opts.engine) form.append('engine', opts.engine);
    if (opts.language) form.append('language', opts.language);
    if (opts.title) form.append('title', opts.title);

    const xhr = new XMLHttpRequest();
    xhr.open('POST', '/api/jobs', true);
    xhr.responseType = 'text';
    xhr.setRequestHeader('Accept', 'application/json');

    if (xhr.upload && typeof onProgress === 'function') {
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable && ev.total > 0) onProgress(ev.loaded, ev.total);
      };
    }
    xhr.onload = () => {
      let data = null;
      try {
        data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch (err) {
        data = null;
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) {
        resolve(data);
        return;
      }
      reject(parseErrorBody(data, xhr.status));
    };
    xhr.onerror = () => reject(new ApiError(UPLOAD_NETWORK_ERROR_MESSAGE, { code: 'NETWORK', status: 0 }));
    xhr.ontimeout = () => reject(new ApiError(UPLOAD_NETWORK_ERROR_MESSAGE, { code: 'NETWORK', status: 0 }));
    xhr.onabort = () => reject(new ApiError('上传已取消', { code: 'ABORTED', status: 0 }));
    xhr.send(form);
  });
}

function jobPath(id) {
  return `/api/jobs/${encodeURIComponent(id)}`;
}

export const api = {
  getHealth() {
    return request('/api/health', { timeoutMs: 5000 });
  },

  getSettings() {
    return request('/api/settings', { timeoutMs: 5000 });
  },

  putSettings(patch) {
    return request('/api/settings', { method: 'PUT', body: patch });
  },

  /**
   * 任务列表（GET /api/jobs）。空参数不传。
   * @param {{page?: number, pageSize?: number, status?: string, q?: string}} params
   */
  listJobs(params = {}) {
    const { page = 1, pageSize = 10, status = '', q = '' } = params;
    const sp = new URLSearchParams();
    sp.set('page', String(page));
    sp.set('page_size', String(pageSize));
    if (status) sp.set('status', status);
    if (q) sp.set('q', q);
    return request(`/api/jobs?${sp.toString()}`);
  },

  getJob(id) {
    return request(jobPath(id));
  },

  deleteJob(id) {
    return request(jobPath(id), { method: 'DELETE' });
  },

  retryJob(id) {
    return request(`${jobPath(id)}/retry`, { method: 'POST' });
  },

  renameSpeakers(id, speakers) {
    return request(`${jobPath(id)}/speakers`, { method: 'PATCH', body: { speakers } });
  },

  getStats() {
    return request('/api/stats');
  },

  createJob
};

/**
 * 将任意错误转为可展示给用户的中文短句（不暴露 code / 堆栈）。
 */
export function errorText(err) {
  if (err instanceof ApiError) return err.message || '操作失败，请稍后重试';
  return '操作失败，请稍后重试';
}
