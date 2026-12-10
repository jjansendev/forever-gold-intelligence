// A tiny DOM for running web/app.js under plain node (no jsdom, no browser, no dependencies).
// Enough for what the dashboard does when it builds cards and handles clicks: elements, text nodes,
// attributes, classList, dataset, style, events, a small querySelector (tag, #id, .class, [attr],
// [attr="v"], descendant combinator), value/checked/disabled, isConnected. Layout, CSS and
// navigation are not modelled.
"use strict";

class Node {
  constructor() { this.parentNode = null; this.childNodes = []; this._listeners = {}; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === Node._root; }
  get parentElement() { return this.parentNode; }
  get firstChild() { return this.childNodes[0] || null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(""); }
  set textContent(v) { this.childNodes.forEach((c) => { c.parentNode = null; }); this.childNodes = []; if (v !== "" && v != null) this.append(String(v)); }
  _adopt(k) {
    if (typeof k === "string") k = new Text(k);
    if (k.parentNode) k.parentNode.removeChild(k);
    k.parentNode = this;
    return k;
  }
  append(...kids) { for (const k of kids) this.childNodes.push(this._adopt(k)); }
  appendChild(k) { this.append(k); return k; }
  prepend(...kids) { this.childNodes.unshift(...kids.map((k) => this._adopt(k))); }
  removeChild(k) { const i = this.childNodes.indexOf(k); if (i >= 0) this.childNodes.splice(i, 1); k.parentNode = null; return k; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  replaceChildren(...kids) { this.childNodes.forEach((c) => { c.parentNode = null; }); this.childNodes = []; this.append(...kids); }
  replaceWith(...kids) {
    const p = this.parentNode; if (!p) return;
    const i = p.childNodes.indexOf(this); this.parentNode = null;
    p.childNodes.splice(i, 1, ...kids.map((k) => p._adopt(k)));
  }
  before(...kids) { const p = this.parentNode; if (!p) return; const i = p.childNodes.indexOf(this); p.childNodes.splice(i, 0, ...kids.map((k) => p._adopt(k))); }
  after(...kids) { const p = this.parentNode; if (!p) return; const i = p.childNodes.indexOf(this); p.childNodes.splice(i + 1, 0, ...kids.map((k) => p._adopt(k))); }
  contains(n) { while (n) { if (n === this) return true; n = n.parentNode; } return false; }
  get nextSibling() { const p = this.parentNode; if (!p) return null; return p.childNodes[p.childNodes.indexOf(this) + 1] || null; }
  get previousSibling() { const p = this.parentNode; if (!p) return null; const i = p.childNodes.indexOf(this); return i > 0 ? p.childNodes[i - 1] : null; }
  addEventListener(t, fn) { (this._listeners[t] = this._listeners[t] || []).push(fn); }
  removeEventListener(t, fn) { this._listeners[t] = (this._listeners[t] || []).filter((f) => f !== fn); }
  dispatchEvent(ev) {
    ev.target = ev.target || this; ev.currentTarget = this;
    const out = (this._listeners[ev.type] || []).map((fn) => fn.call(this, ev));
    if (ev.bubbles && !ev._stop && this.parentNode) this.parentNode.dispatchEvent(ev);
    return out;
  }
}
Node._root = null;

class Text extends Node {
  constructor(t) { super(); this.data = String(t); this.nodeType = 3; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}

class ClassList {
  constructor(el) { this.el = el; }
  _get() { return (this.el.className || "").split(/\s+/).filter(Boolean); }
  contains(c) { return this._get().includes(c); }
  add(...cs) { const s = this._get(); cs.forEach((c) => { if (!s.includes(c)) s.push(c); }); this.el.className = s.join(" "); }
  remove(...cs) { this.el.className = this._get().filter((c) => !cs.includes(c)).join(" "); }
  toggle(c, on) { const has = this.contains(c); if (on === undefined ? has : !on) this.remove(c); else this.add(c); return !has; }
}

class Element extends Node {
  constructor(tag) {
    super(); this.tagName = String(tag).toUpperCase(); this.nodeType = 1; this.attributes = {};
    this.className = ""; this.style = {}; this.dataset = {}; this.classList = new ClassList(this);
    this._value = ""; this.checked = false; this.disabled = false; this.selected = false;
  }
  get value() {
    if (this.tagName !== "SELECT") return this._value;
    const opts = this.querySelectorAll("option"); const o = opts.find((x) => x.selected) || opts[0];
    return o ? o.value : "";
  }
  set value(v) {
    if (this.tagName === "SELECT") { this.querySelectorAll("option").forEach((o) => { o.selected = o.value === String(v); }); return; }
    this._value = String(v);
  }
  get id() { return this.attributes.id || ""; }
  set id(v) { this.attributes.id = String(v); }
  get children() { return this.childNodes.filter((c) => c instanceof Element); }
  get innerText() { return this.textContent; }
  setAttribute(k, v) {
    v = String(v); this.attributes[k] = v;
    if (k === "class") this.className = v;
    else if (k === "value") this.value = v;
    else if (k === "checked") this.checked = true;
    else if (k === "disabled") this.disabled = true;
    else if (k === "selected") this.selected = true;
    else if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = v;
  }
  getAttribute(k) { return k === "class" ? this.className : (k in this.attributes ? this.attributes[k] : null); }
  hasAttribute(k) { return k in this.attributes; }
  removeAttribute(k) { delete this.attributes[k]; if (k === "disabled") this.disabled = false; }
  focus() { Node._doc.activeElement = this; }
  blur() { if (Node._doc.activeElement === this) Node._doc.activeElement = Node._doc.body; }
  click() { if (!this.disabled) this.dispatchEvent(new Event("click", { bubbles: true })); }
  get options() { return this.querySelectorAll("option"); }
  _all() { const out = []; for (const c of this.children) { out.push(c, ...c._all()); } return out; }
  _matches1(sel) {
    const m = sel.match(/^([a-zA-Z0-9]*)((?:[#.][\w-]+|\[[^\]]+\])*)$/);
    if (!m) throw new Error("dom.js: unsupported selector " + sel);
    if (m[1] && this.tagName !== m[1].toUpperCase()) return false;
    for (const part of m[2].match(/[#.][\w-]+|\[[^\]]+\]/g) || []) {
      if (part[0] === "#" && this.id !== part.slice(1)) return false;
      if (part[0] === "." && !this.classList.contains(part.slice(1))) return false;
      if (part[0] === "[") {
        const a = part.slice(1, -1).match(/^([\w-]+)(?:=["']?([^"']*)["']?)?$/);
        const v = this.getAttribute(a[1]);
        if (v === null || (a[2] !== undefined && v !== a[2])) return false;
      }
    }
    return true;
  }
  matches(sel) {
    return sel.split(",").some((alt) => {
      const parts = alt.trim().split(/\s+/);
      if (!this._matches1(parts[parts.length - 1])) return false;
      let n = this.parentNode;
      for (let i = parts.length - 2; i >= 0; i--) { while (n && !(n instanceof Element && n._matches1(parts[i]))) n = n.parentNode; if (!n) return false; n = n.parentNode; }
      return true;
    });
  }
  querySelectorAll(sel) { return this._all().filter((e) => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { let n = this; while (n instanceof Element) { if (n.matches(sel)) return n; n = n.parentNode; } return null; }
  getBoundingClientRect() { return { top: 0, left: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  scrollIntoView() {}
}

class Event {
  constructor(type, o = {}) { this.type = type; this.bubbles = !!o.bubbles; this.defaultPrevented = false; this.key = o.key; }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this._stop = true; }
}

function makeDocument() {
  const doc = new Element("#document");
  doc.createElement = (t) => new Element(t);
  doc.createElementNS = (_ns, t) => new Element(t);
  doc.createTextNode = (t) => new Text(t);
  doc.body = new Element("body");
  doc.documentElement = new Element("html");
  doc.documentElement.append(doc.body);
  doc.childNodes = [doc.documentElement]; doc.documentElement.parentNode = doc;
  doc.activeElement = doc.body;
  doc.visibilityState = "visible";
  Node._root = doc; Node._doc = doc;
  return doc;
}

module.exports = { Node, Text, Element, Event, makeDocument };
