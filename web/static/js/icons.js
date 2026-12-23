// CallScribe 内联 SVG 图标库（纯静态常量，无外链、无图标字体、无 emoji）。
// 图标统一规格：viewBox="0 0 24 24"、fill="none"、stroke="currentColor"、stroke-width="1.75"、
// stroke-linecap="round"、stroke-linejoin="round"、aria-hidden="true"。
// 每个图标由静态形状表描述；icon() 返回 SVG 字符串，iconElement() 通过 DOM API 构造元素。

const SVG_NS = 'http://www.w3.org/2000/svg';

const ICONS = {
  logo: [
    ['rect', { x: 1.5, y: 1.5, width: 21, height: 21, rx: 6, fill: 'var(--brand)', stroke: 'none' }],
    ['path', { d: 'M6.8 10.3v3.4M9.6 8.2v7.6M12.4 9.6v4.8', stroke: '#fff', 'stroke-width': 1.7 }],
    ['path', { d: 'M15.3 8.4h1.9l2.1 2.1v5.1h-4', stroke: '#fff', 'stroke-width': 1.5 }],
    ['path', { d: 'M17.2 8.4v2.1h2.1', stroke: '#fff', 'stroke-width': 1.5 }]
  ],
  wave: [
    ['path', { d: 'M4 10v4' }],
    ['path', { d: 'M8 6.5v11' }],
    ['path', { d: 'M12 4v16' }],
    ['path', { d: 'M16 6.5v11' }],
    ['path', { d: 'M20 10v4' }]
  ],
  upload: [
    ['path', { d: 'M12 15.5V4.5' }],
    ['path', { d: 'M7.5 9L12 4.5 16.5 9' }],
    ['path', { d: 'M4.5 15.5V19a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-3.5' }]
  ],
  'file-audio': [
    ['path', { d: 'M14 3H7.5A1.5 1.5 0 0 0 6 4.5v15A1.5 1.5 0 0 0 7.5 21h9a1.5 1.5 0 0 0 1.5-1.5V7z' }],
    ['path', { d: 'M14 3v4h4' }],
    ['path', { d: 'M9.2 13v3' }],
    ['path', { d: 'M12 11v7' }],
    ['path', { d: 'M14.8 13v3' }]
  ],
  clock: [
    ['circle', { cx: 12, cy: 12, r: 8.5 }],
    ['path', { d: 'M12 7.2V12l3.2 1.9' }]
  ],
  loader: [
    ['path', { d: 'M12 3.5a8.5 8.5 0 1 0 8.5 8.5' }]
  ],
  'check-circle': [
    ['circle', { cx: 12, cy: 12, r: 8.5 }],
    ['path', { d: 'M8.2 12.3l2.6 2.6 5-5.4' }]
  ],
  'alert-triangle': [
    ['path', { d: 'M10.4 5.1L3.2 17.4A1.8 1.8 0 0 0 4.8 20.1h14.4a1.8 1.8 0 0 0 1.6-2.7L13.6 5.1a1.8 1.8 0 0 0-3.2 0z' }],
    ['path', { d: 'M12 9.5v4.2' }],
    ['path', { d: 'M12 16.6h.01', 'stroke-width': 2.4 }]
  ],
  'x-circle': [
    ['circle', { cx: 12, cy: 12, r: 8.5 }],
    ['path', { d: 'M9.3 9.3l5.4 5.4' }],
    ['path', { d: 'M14.7 9.3l-5.4 5.4' }]
  ],
  trash: [
    ['path', { d: 'M4 7h16' }],
    ['path', { d: 'M9.5 7V5.2A1.2 1.2 0 0 1 10.7 4h2.6a1.2 1.2 0 0 1 1.2 1.2V7' }],
    ['path', { d: 'M6.3 7l.8 11.7A1.8 1.8 0 0 0 8.9 20.4h6.2a1.8 1.8 0 0 0 1.8-1.7L17.7 7' }],
    ['path', { d: 'M10.2 11v5.5' }],
    ['path', { d: 'M13.8 11v5.5' }]
  ],
  refresh: [
    ['path', { d: 'M20.5 12a8.5 8.5 0 1 1-2.5-6' }],
    ['path', { d: 'M20.5 3.8v4.6h-4.6' }]
  ],
  download: [
    ['path', { d: 'M12 4v11' }],
    ['path', { d: 'M7.5 10.5L12 15l4.5-4.5' }],
    ['path', { d: 'M4.5 19.5h15' }]
  ],
  pencil: [
    ['path', { d: 'M4 20l1.1-4.2L16.7 4.2a2 2 0 0 1 2.8 0l.3.3a2 2 0 0 1 0 2.8L8.2 18.9 4 20z' }],
    ['path', { d: 'M14.9 6l3.1 3.1' }]
  ],
  search: [
    ['circle', { cx: 11, cy: 11, r: 6.8 }],
    ['path', { d: 'M20 20l-4.2-4.2' }]
  ],
  x: [
    ['path', { d: 'M6 6l12 12' }],
    ['path', { d: 'M18 6L6 18' }]
  ],
  check: [
    ['path', { d: 'M5 12.6l4.4 4.4L19 7.2' }]
  ],
  'chevron-down': [
    ['path', { d: 'M6.5 9.3L12 14.8l5.5-5.5' }]
  ],
  'chevron-left': [
    ['path', { d: 'M14.6 6.2L8.8 12l5.8 5.8' }]
  ],
  'chevron-right': [
    ['path', { d: 'M9.4 6.2l5.8 5.8-5.8 5.8' }]
  ],
  sparkles: [
    ['path', { d: 'M11 3.5l1.7 4.4 4.4 1.7-4.4 1.7L11 15.7l-1.7-4.4-4.4-1.7 4.4-1.7z' }],
    ['path', { d: 'M18 14.5l.9 2.3 2.3.9-2.3.9-.9 2.3-.9-2.3-2.3-.9 2.3-.9z' }]
  ],
  list: [
    ['path', { d: 'M8.5 6.5h11' }],
    ['path', { d: 'M8.5 12h11' }],
    ['path', { d: 'M8.5 17.5h11' }],
    ['path', { d: 'M4.5 6.5h.01', 'stroke-width': 2.2 }],
    ['path', { d: 'M4.5 12h.01', 'stroke-width': 2.2 }],
    ['path', { d: 'M4.5 17.5h.01', 'stroke-width': 2.2 }]
  ],
  'square-check': [
    ['rect', { x: 4, y: 4, width: 16, height: 16, rx: 3.2 }],
    ['path', { d: 'M8.4 12.2l2.4 2.4 4.8-5' }]
  ],
  square: [
    ['rect', { x: 4.5, y: 4.5, width: 15, height: 15, rx: 3 }]
  ],
  tag: [
    ['path', { d: 'M20.2 13.3l-6.9 6.9a2 2 0 0 1-2.8 0L3.5 13.2V3.5h9.7l7 7a2 2 0 0 1 0 2.8z' }],
    ['circle', { cx: 8, cy: 8, r: 1.2, fill: 'currentColor', stroke: 'none' }]
  ],
  sliders: [
    ['path', { d: 'M4 7h9.5' }],
    ['path', { d: 'M17.5 7H20' }],
    ['circle', { cx: 15.5, cy: 7, r: 2.2 }],
    ['path', { d: 'M4 17h2.5' }],
    ['path', { d: 'M10.5 17H20' }],
    ['circle', { cx: 8.5, cy: 17, r: 2.2 }]
  ],
  mic: [
    ['rect', { x: 9, y: 3, width: 6, height: 11, rx: 3 }],
    ['path', { d: 'M5.5 11.2a6.5 6.5 0 0 0 13 0' }],
    ['path', { d: 'M12 17.7V21' }],
    ['path', { d: 'M8.8 21h6.4' }]
  ],
  info: [
    ['circle', { cx: 12, cy: 12, r: 8.5 }],
    ['path', { d: 'M12 11v5.2' }],
    ['path', { d: 'M12 7.8h.01', 'stroke-width': 2.2 }]
  ],
  'file-text': [
    ['path', { d: 'M14 3H7.5A1.5 1.5 0 0 0 6 4.5v15A1.5 1.5 0 0 0 7.5 21h9a1.5 1.5 0 0 0 1.5-1.5V7z' }],
    ['path', { d: 'M14 3v4h4' }],
    ['path', { d: 'M9 12.5h6' }],
    ['path', { d: 'M9 16.5h6' }],
    ['path', { d: 'M9 8.8h2' }]
  ],
  captions: [
    ['rect', { x: 3, y: 5, width: 18, height: 14, rx: 3 }],
    ['path', { d: 'M7 11.3h3.6' }],
    ['path', { d: 'M13.4 11.3H17' }],
    ['path', { d: 'M7 15h10' }]
  ],
  'file-doc': [
    ['path', { d: 'M14 3H7.5A1.5 1.5 0 0 0 6 4.5v15A1.5 1.5 0 0 0 7.5 21h9a1.5 1.5 0 0 0 1.5-1.5V7z' }],
    ['path', { d: 'M14 3v4h4' }],
    ['path', { d: 'M8.8 12.8l1 4.2 2.2-3.4 2.2 3.4 1-4.2' }]
  ],
  braces: [
    ['path', { d: 'M9.2 4.5c-1.8 0-2.7.9-2.7 2.6v2.1c0 1.2-.8 2-2 2.3v1c1.2.3 2 1.1 2 2.3v2.1c0 1.7.9 2.6 2.7 2.6' }],
    ['path', { d: 'M14.8 4.5c1.8 0 2.7.9 2.7 2.6v2.1c0 1.2.8 2 2 2.3v1c-1.2.3-2 1.1-2 2.3v2.1c0 1.7-.9 2.6-2.7 2.6' }]
  ],
  server: [
    ['rect', { x: 4, y: 4, width: 16, height: 7, rx: 2 }],
    ['rect', { x: 4, y: 13, width: 16, height: 7, rx: 2 }],
    ['path', { d: 'M8 7.5h.01', 'stroke-width': 2.2 }],
    ['path', { d: 'M8 16.5h.01', 'stroke-width': 2.2 }],
    ['path', { d: 'M12 7.5h4' }],
    ['path', { d: 'M12 16.5h4' }]
  ],
  cpu: [
    ['rect', { x: 7, y: 7, width: 10, height: 10, rx: 2 }],
    ['rect', { x: 10.3, y: 10.3, width: 3.4, height: 3.4, rx: 0.8 }],
    ['path', { d: 'M9.5 3v4' }],
    ['path', { d: 'M14.5 3v4' }],
    ['path', { d: 'M9.5 17v4' }],
    ['path', { d: 'M14.5 17v4' }],
    ['path', { d: 'M3 9.5h4' }],
    ['path', { d: 'M3 14.5h4' }],
    ['path', { d: 'M17 9.5h4' }],
    ['path', { d: 'M17 14.5h4' }]
  ],
  flask: [
    ['path', { d: 'M9.5 3.5h5' }],
    ['path', { d: 'M10 3.5v5L5.5 16.9a2.8 2.8 0 0 0 2.5 4.1h8a2.8 2.8 0 0 0 2.5-4.1L14 8.5v-5' }],
    ['path', { d: 'M7.7 14.6h8.6' }]
  ]
};

export const ICON_NAMES = Object.keys(ICONS);

function attrsToString(attrs) {
  return Object.keys(attrs)
    .map((key) => `${key}="${String(attrs[key])}"`)
    .join(' ');
}

function shapesToString(shapes) {
  return shapes.map(([tag, attrs]) => `<${tag} ${attrsToString(attrs)}/>`).join('');
}

/**
 * 返回图标的 SVG 字符串（仅使用静态常量表，不接受外部文本）。
 * @param {string} name 图标名
 * @param {number} size 边长（px）
 * @param {string} className 额外 class
 */
export function icon(name, size = 16, className = '') {
  const shapes = ICONS[name];
  if (!shapes) return '';
  const cls = ['icon', className].filter(Boolean).join(' ');
  const spin = name === 'loader' ? ' spinner' : '';
  return (
    `<svg xmlns="${SVG_NS}" class="${cls}${spin}" width="${size}" height="${size}" viewBox="0 0 24 24" ` +
    `fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" ` +
    `aria-hidden="true" focusable="false">${shapesToString(shapes)}</svg>`
  );
}

function buildShape(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const key of Object.keys(attrs)) {
    node.setAttribute(key, String(attrs[key]));
  }
  return node;
}

/**
 * 构造 SVGElement（通过 createElementNS，图标形状来自静态常量表）。
 * @param {string} name 图标名
 * @param {number} size 边长（px）
 * @param {string} className 额外 class
 * @returns {SVGSVGElement}
 */
export function iconElement(name, size = 16, className = '') {
  const shapes = ICONS[name] || ICONS.info;
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', ['icon', name === 'loader' ? 'spinner' : '', className].filter(Boolean).join(' '));
  svg.setAttribute('width', String(size));
  svg.setAttribute('height', String(size));
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.75');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  for (const [tag, attrs] of shapes) {
    svg.appendChild(buildShape(tag, attrs));
  }
  return svg;
}
