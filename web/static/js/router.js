// 纯 hash 路由解析（DESIGN §2.2 / API §4）：
// 合法路由仅四个： #/workbench 、 #/workbench/{jobId} 、 #/history 、 #/settings 。
// 空 hash、#、#/、无法识别的路由 → 调用方 location.replace('#/workbench')。

const JOB_ID_RE = /^[0-9a-f]{32}$/;

/**
 * 解析 location.hash。
 * 返回：
 *  - { redirect: '#/workbench' }                       需要重定向
 *  - { name: 'workbench', jobId: null }                工作台（未选任务）
 *  - { name: 'workbench', jobId: '<id>', validJobId }  工作台详情（invalid 时按 404 渲染，不跳转）
 *  - { name: 'history' }
 *  - { name: 'settings' }
 */
export function parseRoute(hash) {
  const raw = String(hash || '').replace(/^#/, '');
  if (raw === '' || raw === '/') return { redirect: '#/workbench' };

  // 去掉查询串（本项目路由不使用查询参数；带 ? 的未知路由按未识别处理）
  const path = raw;

  if (path === '/workbench' || path === '/workbench/') {
    return { name: 'workbench', jobId: null };
  }
  if (path === '/history' || path === '/history/') {
    return { name: 'history' };
  }
  if (path === '/settings' || path === '/settings/') {
    return { name: 'settings' };
  }

  const m = /^\/workbench\/([^/]+)\/?$/.exec(path);
  if (m) {
    const jobId = m[1];
    return { name: 'workbench', jobId, validJobId: JOB_ID_RE.test(jobId) };
  }

  return { redirect: '#/workbench' };
}
