// Node harness for companion/preview.html (T-010). Offline, no dependencies.
//
// Usage: node tests/companion_preview_harness.js <preview.html>  < request.json
// request.json is a list of ops; the output is a JSON list of results.
//   {"op": "api", "fn": "<name>", "args": [...]}          -> return value
//   {"op": "model", "data": {...}, "now": "<ISO>"}        -> buildModel(data, now)
//   {"op": "renderText", "text": "...", "now": "<ISO>"}   -> rendered DOM summary
//   {"op": "renderData", "data": {...}, "now": "<ISO>"}   -> rendered DOM summary
//   {"op": "sample"}                                       -> embedded sample JSON text
//
// The page script runs in a vm context with no window/document, so only the
// pure API loads. Rendering uses a tiny DOM mock that throws on innerHTML /
// outerHTML / insertAdjacentHTML, so any HTML-string injection fails loudly.
'use strict';
const fs = require('fs');
const vm = require('vm');

const html = fs.readFileSync(process.argv[2], 'utf8');
const mainMatch = html.match(/<script id="waypoint-preview-js">([\s\S]*?)<\/script>/);
const sampleMatch = html.match(/<script type="application\/json" id="sample-data">([\s\S]*?)<\/script>/);
if (!mainMatch) throw new Error('main script block not found');

function forbid(name) {
  return { get() { throw new Error(name + ' read'); }, set() { throw new Error(name + ' used'); } };
}

class MockText {
  constructor(text) { this.nodeType = 3; this.data = String(text); }
  get textContent() { return this.data; }
}

class MockElement {
  constructor(tag) {
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.attributes = {};
    this.listeners = {};
  }
  appendChild(child) {
    if (!(child instanceof MockElement) && !(child instanceof MockText)) throw new Error('appendChild: not a node');
    this.childNodes.push(child);
    return child;
  }
  setAttribute(name, value) {
    if (/^on/i.test(name)) throw new Error('inline event handler attribute: ' + name);
    this.attributes[String(name)] = String(value);
  }
  getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attributes, name) ? this.attributes[name] : null; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { this.childNodes = [new MockText(v == null ? '' : v)]; }
}
for (const prop of ['innerHTML', 'outerHTML', 'insertAdjacentHTML']) {
  Object.defineProperty(MockElement.prototype, prop, forbid(prop));
}

const mockDocument = {
  createElement: (tag) => new MockElement(tag),
  createTextNode: (text) => new MockText(text),
  write() { throw new Error('document.write used'); },
};

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function serialize(node) {
  if (node instanceof MockText) return esc(node.data);
  const attrs = Object.keys(node.attributes).sort().map((k) => ` ${k}="${esc(node.attributes[k])}"`).join('');
  const tag = node.tagName.toLowerCase();
  return `<${tag}${attrs}>${node.childNodes.map(serialize).join('')}</${tag}>`;
}

function walk(node, out) {
  if (node instanceof MockElement) {
    out.push(node);
    node.childNodes.forEach((c) => walk(c, out));
  }
  return out;
}

function summary(node) {
  const els = walk(node, []);
  const byTestId = {};
  for (const el of els) {
    const id = el.getAttribute('data-testid');
    if (id) (byTestId[id] = byTestId[id] || []).push(el.textContent);
  }
  return {
    html: serialize(node),
    text: node.textContent,
    tags: [...new Set(els.map((e) => e.tagName.toLowerCase()))].sort(),
    attrs: [...new Set(els.flatMap((e) => Object.keys(e.attributes)))].sort(),
    testids: byTestId,
  };
}

const context = vm.createContext({ console, Date, Math, JSON, Number, String, Object, Array, isFinite, isNaN, parseInt });
vm.runInContext(mainMatch[1], context, { filename: 'preview.html' });
const api = context.WaypointPreview;
if (!api) throw new Error('WaypointPreview API not exported');

const req = JSON.parse(fs.readFileSync(0, 'utf8'));
const out = req.map((op) => {
  try {
    if (op.op === 'api') return { ok: true, value: api[op.fn](...(op.args || [])) };
    if (op.op === 'model') return { ok: true, value: JSON.parse(JSON.stringify(api.buildModel(op.data, Date.parse(op.now)))) };
    if (op.op === 'renderText') {
      const r = api.renderText(mockDocument, op.text, Date.parse(op.now));
      return { ok: true, value: { valid: r.ok, errors: r.errors, dom: summary(r.node) } };
    }
    if (op.op === 'renderData') {
      const node = api.renderData(op.data, new Date(Date.parse(op.now)), mockDocument);
      return { ok: true, value: { dom: summary(node) } };
    }
    if (op.op === 'sample') return { ok: true, value: sampleMatch ? sampleMatch[1] : null };
    return { ok: false, error: 'unknown op ' + op.op };
  } catch (e) {
    return { ok: false, error: String(e && e.stack || e) };
  }
});
process.stdout.write(JSON.stringify(out));
