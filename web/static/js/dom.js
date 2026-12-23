// 极简 DOM 构造助手：所有动态文本一律通过 textContent / 文本节点写入，
// 全项目不使用 innerHTML 拼接动态数据。

/**
 * 创建元素。
 * @param {string} tag 标签名
 * @param {Object|null} attrs 属性表（class / text / value / checked / style / dataset / on* 事件等）
 * @param {...any} children 子节点（Node、字符串、数组；null/undefined/false 忽略）
 */
export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  if (attrs) {
    for (const key of Object.keys(attrs)) {
      const value = attrs[key];
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') {
        node.className = value;
      } else if (key === 'text') {
        node.textContent = value;
      } else if (key === 'value') {
        node.value = value;
      } else if (key === 'checked') {
        node.checked = Boolean(value);
      } else if (key === 'style' && typeof value === 'object') {
        for (const prop of Object.keys(value)) {
          if (prop.startsWith('--')) node.style.setProperty(prop, value[prop]);
          else node.style[prop] = value[prop];
        }
      } else if (key === 'dataset' && typeof value === 'object') {
        for (const prop of Object.keys(value)) {
          if (value[prop] !== null && value[prop] !== undefined) node.dataset[prop] = String(value[prop]);
        }
      } else if (key.startsWith('on') && typeof value === 'function') {
        node.addEventListener(key.slice(2).toLowerCase(), value);
      } else if (value === true) {
        node.setAttribute(key, '');
      } else {
        node.setAttribute(key, String(value));
      }
    }
  }
  append(node, children);
  return node;
}

export function append(parent, children) {
  const list = Array.isArray(children) ? children.flat(Infinity) : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    parent.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return parent;
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}
