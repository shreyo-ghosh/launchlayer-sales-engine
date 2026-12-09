'use strict';
// Minimal DOM for driving docs/friday-next/index.html under Node's vm.
// It implements only what the dashboard uses, and throws on innerHTML so a
// regression to HTML-string rendering fails the tests.
const VOID = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr']);
const RAW = new Set(['script', 'style', 'textarea', 'title']);
const ENTITIES = {amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: '\u00a0', middot: '·', rarr: '→', larr: '←', hellip: '…', mdash: '—', ndash: '–', times: '×', copy: '©'};
const decode = s => s.replace(/&(#x[0-9a-f]+|#[0-9]+|[a-z]+);/gi, (m, e) => e[0] === '#' ? String.fromCodePoint(e[1].toLowerCase() === 'x' ? parseInt(e.slice(2), 16) : Number(e.slice(1))) : ENTITIES[e.toLowerCase()] ?? m);
const BUBBLES = new Set(['click', 'submit', 'input', 'change', 'keydown', 'keyup', 'reset']);

class Event {
  constructor(type, init = {}) {
    Object.assign(this, init);
    this.type = type;
    this.bubbles = init.bubbles ?? BUBBLES.has(type);
    this.cancelable = init.cancelable ?? true;
    this.defaultPrevented = false;
    this.target = null;
    this.currentTarget = null;
    this._stop = false;
  }
  preventDefault() { if (this.cancelable) this.defaultPrevented = true; }
  stopPropagation() { this._stop = true; }
}

class Node {
  constructor(doc) { this.ownerDocument = doc; this.parentNode = null; this.childNodes = []; this._listeners = {}; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get nextSibling() { const p = this.parentNode; return p ? p.childNodes[p.childNodes.indexOf(this) + 1] || null : null; }
  get previousSibling() { const p = this.parentNode; return p ? p.childNodes[p.childNodes.indexOf(this) - 1] || null : null; }
  get children() { return this.childNodes.filter(n => n.nodeType === 1); }
  get firstElementChild() { return this.children[0] || null; }
  get childElementCount() { return this.children.length; }
  _touch() { if (this.ownerDocument) this.ownerDocument._mutations++; }
  remove() { const p = this.parentNode; if (p) { p.childNodes.splice(p.childNodes.indexOf(this), 1); this.parentNode = null; p._touch(); } }
  contains(n) { for (; n; n = n.parentNode) if (n === this) return true; return false; }
  _adopt(n) {
    if (typeof n === 'string') n = new Text(this.ownerDocument || this, n);
    if (!(n instanceof Node)) throw new TypeError('append expects a Node or string, got ' + typeof n);
    if (n.contains(this)) throw new Error('HierarchyRequestError');
    n.remove();
    n.parentNode = this;
    return n;
  }
  appendChild(n) { n = this._adopt(n); this.childNodes.push(n); this._touch(); return n; }
  append(...nodes) { for (const n of nodes) this.appendChild(n); }
  prepend(...nodes) { nodes.reverse().forEach(n => this.insertBefore(n, this.firstChild)); }
  insertBefore(n, ref) {
    if (!ref) return this.appendChild(n);
    n = this._adopt(n);
    this.childNodes.splice(this.childNodes.indexOf(ref), 0, n);
    this._touch();
    return n;
  }
  replaceChildren(...nodes) {
    for (const c of [...this.childNodes]) c.parentNode = null;
    this.childNodes = [];
    this.append(...nodes);
    this._touch();
  }
  get textContent() { return this.childNodes.map(c => c.textContent).join(''); }
  set textContent(v) { this.replaceChildren(); v = v == null ? '' : String(v); if (v) this.appendChild(new Text(this.ownerDocument, v)); }
  addEventListener(type, fn) { (this._listeners[type] ||= []).push(fn); }
  removeEventListener(type, fn) { const l = this._listeners[type]; if (l) l.splice(l.indexOf(fn) >>> 0, 1); }
  dispatchEvent(ev) {
    ev.target = this;
    const path = [];
    for (let n = this; n; n = n.parentNode) path.push(n);
    for (const n of ev.bubbles ? path : [this]) {
      ev.currentTarget = n;
      const prop = n['on' + ev.type];
      if (typeof prop === 'function') prop.call(n, ev);
      for (const fn of [...(n._listeners[ev.type] || [])]) fn.call(n, ev);
      if (ev._stop) break;
    }
    return !ev.defaultPrevented;
  }
  _walk(fn) { for (const c of this.childNodes) if (c.nodeType === 1) { if (fn(c) === true) return c; const r = c._walk(fn); if (r) return r; } return null; }
  _all(pred) { const out = []; this._walk(n => { if (pred(n)) out.push(n); }); return out; }
  getElementsByTagName(tag) { tag = tag.toLowerCase(); return this._all(n => tag === '*' || n.localName === tag); }
  querySelectorAll(sel) { const parts = sel.split(',').map(s => s.trim()).filter(Boolean).map(parseSimple); return this._all(n => parts.some(p => p(n))); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

function parseSimple(sel) {
  if (/[\s>+~]/.test(sel)) throw new Error('Unsupported selector in test DOM: ' + sel);
  const tests = [];
  const re = /([a-z][a-z0-9-]*)|#([\w-]+)|\.([\w-]+)|\[([\w-]+)(?:="([^"]*)")?\]/gi;
  let m, consumed = 0;
  while ((m = re.exec(sel))) {
    consumed += m[0].length;
    if (m[1]) { const t = m[1].toLowerCase(); tests.push(n => n.localName === t); }
    else if (m[2]) tests.push(n => n.id === m[2]);
    else if (m[3]) tests.push(n => n.classList.contains(m[3]));
    else tests.push(n => m[5] === undefined ? n.hasAttribute(m[4]) : n.getAttribute(m[4]) === m[5]);
  }
  if (consumed !== sel.length) throw new Error('Unsupported selector in test DOM: ' + sel);
  return n => tests.every(t => t(n));
}

class Text extends Node {
  constructor(doc, data) { super(doc); this.nodeType = 3; this.data = String(data); }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); this._touch(); }
  get childNodes() { return []; }
  set childNodes(v) {}
}

const BOOL_ATTRS = ['hidden', 'disabled', 'open', 'required', 'multiple', 'readOnly', 'autofocus', 'novalidate'];
const STR_ATTRS = {name: 'name', href: 'href', target: 'target', rel: 'rel', title: 'title', placeholder: 'placeholder', min: 'min', max: 'max', step: 'step', accept: 'accept', download: 'download', htmlFor: 'for', autocomplete: 'autocomplete', inputMode: 'inputmode', lang: 'lang', role: 'role', src: 'src', alt: 'alt', pattern: 'pattern'};
const NUM_ATTRS = {maxLength: 'maxlength', minLength: 'minlength', rows: 'rows', cols: 'cols', tabIndex: 'tabindex', width: 'width', height: 'height'};

class Element extends Node {
  constructor(doc, tag) {
    super(doc);
    this.nodeType = 1;
    this.localName = tag.toLowerCase();
    this.tagName = this.localName.toUpperCase();
    this._attrs = new Map();
    this.style = {};
    this.dataset = {};
  }
  get attributes() { return [...this._attrs].map(([name, value]) => ({name, value})); }
  getAttribute(k) { k = k.toLowerCase(); return this._attrs.has(k) ? this._attrs.get(k) : null; }
  setAttribute(k, v) { this._attrs.set(k.toLowerCase(), String(v)); this._touch(); }
  removeAttribute(k) { this._attrs.delete(k.toLowerCase()); this._touch(); }
  hasAttribute(k) { return this._attrs.has(k.toLowerCase()); }
  toggleAttribute(k, force) { const on = force === undefined ? !this.hasAttribute(k) : !!force; on ? this.setAttribute(k, '') : this.removeAttribute(k); return on; }
  get id() { return this.getAttribute('id') || ''; }
  set id(v) { this.setAttribute('id', v); }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', v); }
  get classList() {
    const self = this, list = () => self.className.split(/\s+/).filter(Boolean);
    return {
      add: (...c) => { self.className = [...new Set([...list(), ...c])].join(' '); },
      remove: (...c) => { self.className = list().filter(x => !c.includes(x)).join(' '); },
      toggle: (c, force) => { const on = force === undefined ? !list().includes(c) : !!force; self.className = (on ? [...new Set([...list(), c])] : list().filter(x => x !== c)).join(' '); return on; },
      contains: c => list().includes(c),
    };
  }
  get innerHTML() { throw new Error('innerHTML read is not allowed in the dashboard'); }
  set innerHTML(v) { throw new Error('innerHTML write is not allowed in the dashboard'); }
  get outerHTML() { throw new Error('outerHTML is not allowed in the dashboard'); }
  set outerHTML(v) { throw new Error('outerHTML is not allowed in the dashboard'); }
  insertAdjacentHTML() { throw new Error('insertAdjacentHTML is not allowed in the dashboard'); }
  get innerText() { return this.textContent; }
  set innerText(v) { this.textContent = v; }
  get type() {
    const t = this.getAttribute('type');
    if (this.localName === 'button') return t && ['submit', 'button', 'reset'].includes(t.toLowerCase()) ? t.toLowerCase() : 'submit';
    if (this.localName === 'input') return (t || 'text').toLowerCase();
    return t || '';
  }
  set type(v) { this.setAttribute('type', v); }
  get form() { for (let n = this.parentNode; n; n = n.parentNode) if (n.localName === 'form') return n; return null; }
  get options() { return this.localName === 'select' ? this.getElementsByTagName('option') : undefined; }
  get selectedOption() {
    const opts = this.options;
    return opts.find(o => o._selected) || (this._cleared ? null : opts.find(o => o._selected === undefined && o.hasAttribute('selected'))) || (this._cleared ? null : opts.find(o => !o.disabled) || opts[0] || null);
  }
  get selectedIndex() { return this.localName === 'select' ? this.options.indexOf(this.selectedOption) : undefined; }
  set selectedIndex(i) { this.options.forEach((o, j) => { o._selected = j === i; }); this._cleared = i < 0; }
  get selected() { return this._selected ?? this.hasAttribute('selected'); }
  set selected(v) { const s = this.parentNode && this.closestSelect(); if (s && v) s.options.forEach(o => { o._selected = o === this; }); else this._selected = !!v; }
  closestSelect() { for (let n = this.parentNode; n; n = n.parentNode) if (n.localName === 'select') return n; return null; }
  get value() {
    switch (this.localName) {
      case 'input':
        if (this.type === 'file') return this.files && this.files.length ? 'C:\\fakepath\\' + this.files[0].name : '';
        if (this._value !== undefined) return this._value;
        return this.getAttribute('value') ?? (['checkbox', 'radio'].includes(this.type) ? 'on' : '');
      case 'textarea': return this._value !== undefined ? this._value : this.textContent;
      case 'select': { const o = this.selectedOption; return o ? o.value : ''; }
      case 'option': return this.getAttribute('value') ?? this.textContent;
      default: return this._value;
    }
  }
  set value(v) {
    v = v == null ? '' : String(v);
    if (this.localName === 'select') {
      let hit = false;
      for (const o of this.options) { o._selected = !hit && o.value === v; if (o._selected) hit = true; }
      this._cleared = !hit;
    } else if (this.localName === 'option') this.setAttribute('value', v);
    else if (this.localName === 'input' && this.type === 'file') { if (v === '') this.files = []; else throw new Error('InvalidStateError: file input value can only be cleared'); }
    else this._value = v;
    this._touch();
  }
  get defaultValue() { return this.localName === 'textarea' ? this.textContent : this.getAttribute('value') ?? ''; }
  get checked() { return this._checked ?? this.hasAttribute('checked'); }
  set checked(v) { this._checked = !!v; this._touch(); }
  get defaultChecked() { return this.hasAttribute('checked'); }
  focus() { if (this.ownerDocument) this.ownerDocument.activeElement = this; }
  blur() { if (this.ownerDocument && this.ownerDocument.activeElement === this) this.ownerDocument.activeElement = null; }
  scrollIntoView() {}
  getBoundingClientRect() { return {x: 0, y: 0, width: 0, height: 0, top: 0, left: 0, right: 0, bottom: 0}; }
  get disabledByAncestor() { for (let n = this.parentNode; n && n.nodeType === 1; n = n.parentNode) if (n.localName === 'fieldset' && n.disabled) return true; return false; }
  click() {
    if (this.disabled || this.disabledByAncestor) return;
    const checkbox = this.localName === 'input' && ['checkbox', 'radio'].includes(this.type);
    const was = this.checked;
    if (checkbox) this.checked = this.type === 'radio' ? true : !was;
    const ok = this.dispatchEvent(new Event('click'));
    if (checkbox) {
      if (!ok) this.checked = was;
      else { this.dispatchEvent(new Event('input')); this.dispatchEvent(new Event('change')); }
      return;
    }
    if (!ok) return;
    const submitter = (this.localName === 'button' && this.type === 'submit') || (this.localName === 'input' && this.type === 'submit');
    if (submitter && this.form) this.form.requestSubmit(this);
    if (this.localName === 'button' && this.type === 'reset' && this.form) this.form.reset();
    if (this.localName === 'a' && this.ownerDocument) this.ownerDocument._clicks.push({href: this.href, download: this.download});
    if (this.localName === 'summary' && this.parentNode && this.parentNode.localName === 'details') this.parentNode.open = !this.parentNode.open;
  }
  // <form>
  requestSubmit(submitter) {
    if (this.localName !== 'form') throw new Error('requestSubmit on non-form');
    const ev = new Event('submit', {submitter});
    if (this.dispatchEvent(ev)) this.ownerDocument._navigations.push({form: this.id, note: 'native form submission (not prevented)'});
  }
  submit() { this.ownerDocument._navigations.push({form: this.id, note: 'form.submit()'}); }
  reset() {
    if (this.localName !== 'form') throw new Error('reset on non-form');
    for (const n of this._all(x => ['input', 'textarea', 'select'].includes(x.localName))) {
      delete n._value; delete n._checked; delete n._cleared;
      if (n.localName === 'input' && n.type === 'file') n.files = [];
      if (n.localName === 'select') for (const o of n.options) delete o._selected;
      n._touch();
    }
    this.dispatchEvent(new Event('reset'));
  }
  // <dialog>
  showModal() { if (this.localName !== 'dialog') throw new Error('showModal on non-dialog'); this.open = true; this.ownerDocument._modal = this; }
  close() { if (!this.open) return; this.open = false; this.dispatchEvent(new Event('close', {bubbles: false})); }
  // <canvas>
  getContext() {
    if (this.localName !== 'canvas') return null;
    const calls = this._ctxCalls ||= [];
    return new Proxy({}, {
      get(_, k) {
        if (k === 'measureText') return t => ({width: String(t).length * 20});
        if (k === 'canvas') return this;
        return (...a) => { calls.push([k, ...a]); };
      },
      set() { return true; },
    });
  }
  toBlob(cb) { setTimeout(() => cb(new (globalThis.Blob)(['png'])), 0); }
}
for (const k of BOOL_ATTRS) Object.defineProperty(Element.prototype, k, {get() { return this.hasAttribute(k); }, set(v) { this.toggleAttribute(k, !!v); }, configurable: true});
for (const [k, a] of Object.entries(STR_ATTRS)) Object.defineProperty(Element.prototype, k, {get() { return this.getAttribute(a) ?? ''; }, set(v) { this.setAttribute(a, v); }, configurable: true});
for (const [k, a] of Object.entries(NUM_ATTRS)) Object.defineProperty(Element.prototype, k, {get() { const v = this.getAttribute(a); return v == null ? (k === 'tabIndex' ? -1 : 0) : Number(v); }, set(v) { this.setAttribute(a, v); }, configurable: true});

class Document extends Node {
  constructor() {
    super(null);
    this.nodeType = 9;
    this.ownerDocument = this;
    this.hidden = false;
    this.activeElement = null;
    this._mutations = 0;
    this._clicks = [];
    this._navigations = [];
    this._parseErrors = [];
  }
  createElement(tag) { return new Element(this, tag); }
  createTextNode(s) { return new Text(this, s); }
  getElementById(id) { return this._walk(n => n.id === id) || null; }
  get documentElement() { return this.children[0] || null; }
  get body() { return this.getElementsByTagName('body')[0] || null; }
  get head() { return this.getElementsByTagName('head')[0] || null; }
}

function parseAttrs(src, el) {
  const re = /([^\s"'>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  let m;
  while ((m = re.exec(src))) el._attrs.set(m[1].toLowerCase(), decode(m[2] ?? m[3] ?? m[4] ?? ''));
}

function parseHTML(html, doc = new Document()) {
  const stack = [doc];
  const top = () => stack[stack.length - 1];
  const re = /<!--[\s\S]*?-->|<!doctype[^>]*>|<\/([a-zA-Z][a-zA-Z0-9-]*)\s*>|<([a-zA-Z][a-zA-Z0-9-]*)((?:\s+[^\s"'>\/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*)\s*(\/?)>/gi;
  let m, last = 0;
  const text = s => { if (s && (s.trim() || top().nodeType === 1)) top().appendChild(new Text(doc, decode(s))); };
  while ((m = re.exec(html))) {
    text(html.slice(last, m.index));
    last = re.lastIndex;
    if (m[1]) {
      const t = m[1].toLowerCase();
      let k = stack.length - 1;
      while (k > 0 && stack[k].localName !== t) k--;
      if (k === 0) doc._parseErrors.push('Unmatched </' + t + '>');
      else {
        if (k !== stack.length - 1) doc._parseErrors.push('Implicitly closed <' + stack.slice(k + 1).map(n => n.localName).join('>, <') + '> by </' + t + '>');
        stack.length = k;
      }
    } else if (m[2]) {
      const t = m[2].toLowerCase(), el = doc.createElement(t);
      parseAttrs(m[3] || '', el);
      top().appendChild(el);
      if (RAW.has(t)) {
        const end = html.toLowerCase().indexOf('</' + t, last);
        if (end < 0) throw new Error('Unterminated <' + t + '>');
        const raw = html.slice(last, end);
        if (raw) el.appendChild(new Text(doc, t === 'script' || t === 'style' ? raw : decode(raw)));
        stack.push(el);
        re.lastIndex = last = end;
      } else if (!VOID.has(t) && !m[4]) stack.push(el);
    }
  }
  text(html.slice(last));
  if (stack.length > 1) doc._parseErrors.push('Unclosed: ' + stack.slice(1).map(n => n.localName).join(', '));
  return doc;
}

class MemoryStorage {
  constructor() { this._m = new Map(); }
  getItem(k) { return this._m.has(k) ? this._m.get(k) : null; }
  setItem(k, v) { this._m.set(k, String(v)); }
  removeItem(k) { this._m.delete(k); }
  clear() { this._m.clear(); }
  get length() { return this._m.size; }
}

class FakeFile {
  constructor(name, content, type = 'application/octet-stream') {
    this.name = name;
    this._buf = Buffer.from(content);
    this.size = this._buf.length;
    this.type = type;
  }
  async text() { return this._buf.toString('utf8'); }
  async arrayBuffer() { return this._buf.buffer.slice(this._buf.byteOffset, this._buf.byteOffset + this._buf.length); }
}

module.exports = {Document, Element, Text, Event, parseHTML, MemoryStorage, FakeFile};
