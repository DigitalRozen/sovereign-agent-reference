// node --test test/*.test.mjs   (or: npm test)
//
// Runs the built bundle (../agent_api/static/openui-card.js) the way the run page does,
// in a vm context with a minimal DOM, and checks that it never builds code from strings.
//
// The run page's CSP has no 'unsafe-eval'. A blocked `new Function` or `eval` is
// reported as a securitypolicyviolation even when the bundle catches the error, so
// "never called" is the bar, not "did not crash". Here:
// - code generation from strings is off for the context (like the CSP), and
// - Function, eval and the Function constructors reachable from prototypes are
//   replaced by traps that record every call before throwing.
// The card must still render, so the test cannot pass by the bundle not running.

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import vm from "node:vm";

const here = import.meta.dirname;
const BUNDLE = readFileSync(join(here, "..", "..", "agent_api", "static", "openui-card.js"), "utf8");
const SCRIPTED = readFileSync(join(here, "fixtures", "scripted-card.openui"), "utf8");

// ---- a minimal DOM: just what react-dom's client renderer touches here ----

const ELEMENT = 1;
const TEXT = 3;
const DOCUMENT = 9;

class Node {
  constructor(ownerDocument, nodeType, nodeName) {
    this.ownerDocument = ownerDocument;
    this.nodeType = nodeType;
    this.nodeName = nodeName;
    this.childNodes = [];
    this.parentNode = null;
    this.listeners = [];
  }
  get firstChild() {
    return this.childNodes[0] ?? null;
  }
  get lastChild() {
    return this.childNodes.at(-1) ?? null;
  }
  get nextSibling() {
    const siblings = this.parentNode?.childNodes ?? [];
    return siblings[siblings.indexOf(this) + 1] ?? null;
  }
  get previousSibling() {
    const siblings = this.parentNode?.childNodes ?? [];
    return siblings[siblings.indexOf(this) - 1] ?? null;
  }
  appendChild(child) {
    return this.insertBefore(child, null);
  }
  insertBefore(child, ref) {
    child.parentNode?.removeChild(child);
    const index = ref ? this.childNodes.indexOf(ref) : this.childNodes.length;
    this.childNodes.splice(index < 0 ? this.childNodes.length : index, 0, child);
    child.parentNode = this;
    return child;
  }
  removeChild(child) {
    const index = this.childNodes.indexOf(child);
    if (index >= 0) this.childNodes.splice(index, 1);
    child.parentNode = null;
    return child;
  }
  addEventListener(type) {
    this.listeners.push(type);
  }
  removeEventListener() {}
  get textContent() {
    return this.childNodes.map((c) => c.textContent).join("");
  }
  set textContent(value) {
    for (const child of [...this.childNodes]) this.removeChild(child);
    if (value !== "" && value != null) this.appendChild(this.ownerDocument.createTextNode(String(value)));
  }
}

class Text extends Node {
  constructor(ownerDocument, data) {
    super(ownerDocument, TEXT, "#text");
    this.data = data;
  }
  get nodeValue() {
    return this.data;
  }
  set nodeValue(value) {
    this.data = String(value);
  }
  get textContent() {
    return this.data;
  }
  set textContent(value) {
    this.data = String(value);
  }
}

class Element extends Node {
  constructor(ownerDocument, tagName, namespaceURI) {
    super(ownerDocument, ELEMENT, tagName.toUpperCase());
    this.tagName = this.nodeName;
    this.localName = tagName.toLowerCase();
    this.namespaceURI = namespaceURI;
    this.attributes = new Map();
    const style = {};
    style.setProperty = (name, value) => {
      style[name] = value;
    };
    style.removeProperty = (name) => {
      delete style[name];
    };
    this.style = style;
  }
  setAttribute(name, value) {
    this.attributes.set(name, String(value));
  }
  setAttributeNS(_ns, name, value) {
    this.setAttribute(name, value);
  }
  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }
  hasAttribute(name) {
    return this.attributes.has(name);
  }
  removeAttribute(name) {
    this.attributes.delete(name);
  }
  removeAttributeNS(_ns, name) {
    this.removeAttribute(name);
  }
  get id() {
    return this.getAttribute("id") ?? "";
  }
  // Form control properties react-dom sets on <input>. type, name and defaultValue
  // reflect to attributes as in a browser; value is the live value a form submits.
  get type() {
    return this.getAttribute("type") ?? "";
  }
  set type(value) {
    this.setAttribute("type", value);
  }
  get name() {
    return this.getAttribute("name") ?? "";
  }
  set name(value) {
    this.setAttribute("name", value);
  }
  get defaultValue() {
    return this.getAttribute("value") ?? "";
  }
  set defaultValue(value) {
    this.setAttribute("value", value);
  }
  get value() {
    return this._value ?? this.defaultValue;
  }
  set value(value) {
    this._value = String(value);
  }
  get outerHTML() {
    const attrs = [...this.attributes].map(([k, v]) => ` ${k}="${escapeHtml(v)}"`).join("");
    const inner = this.childNodes.map((c) => (c.nodeType === TEXT ? escapeHtml(c.data) : c.outerHTML)).join("");
    return `<${this.localName}${attrs}>${inner}</${this.localName}>`;
  }
  get innerHTML() {
    return this.childNodes.map((c) => (c.nodeType === TEXT ? escapeHtml(c.data) : c.outerHTML)).join("");
  }
}

class Document extends Node {
  constructor() {
    super(null, DOCUMENT, "#document");
    this.ownerDocument = null;
    this.readyState = "complete";
    this.documentElement = this.createElement("html");
    this.appendChild(this.documentElement);
    this.body = this.createElement("body");
    this.documentElement.appendChild(this.body);
    this.activeElement = this.body;
  }
  createElement(tagName) {
    return new Element(this, tagName, "http://www.w3.org/1999/xhtml");
  }
  createElementNS(namespaceURI, tagName) {
    return new Element(this, tagName, namespaceURI);
  }
  createTextNode(data) {
    return new Text(this, String(data));
  }
  getElementById(id) {
    const walk = (node) => {
      if (node.nodeType === ELEMENT && node.getAttribute("id") === id) return node;
      for (const child of node.childNodes) {
        const found = walk(child);
        if (found) return found;
      }
      return null;
    };
    return walk(this);
  }
}

function escapeHtml(value) {
  return value.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

/** Builds the run page's card markup: the mount point and the JSON source script. */
function runPage(cardSource, verifiedDraftId, csrfToken) {
  const document = new Document();
  const target = document.createElement("div");
  target.setAttribute("id", "openui-card");
  target.setAttribute("data-verified-draft-id", verifiedDraftId);
  target.setAttribute("data-csrf-token", csrfToken);
  const source = document.createElement("script");
  source.setAttribute("id", "openui-card-source");
  source.setAttribute("type", "application/json");
  source.textContent = JSON.stringify(cardSource);
  document.body.appendChild(target);
  document.body.appendChild(source);
  return { document, target };
}

// ---- the vm context, with every string-to-code path trapped ----

/** A vm context like the page under CSP: code from strings is refused and recorded. */
function trappedContext() {
  const dynamicCode = [];
  const context = vm.createContext(
    {
      __recordDynamicCode: (name, args) =>
        dynamicCode.push({ name, args: args.map(String), stack: new Error().stack }),
    },
    { codeGeneration: { strings: false, wasm: false }, name: "openui-card bundle" },
  );
  // Trap Function, eval and the constructors of every function kind, so neither
  // `new Function(...)` nor `(function () {}).constructor(...)` gets through unseen.
  vm.runInContext(
    `(() => {
      const record = globalThis.__recordDynamicCode;
      delete globalThis.__recordDynamicCode;
      const trap = (name, original) => new Proxy(original, {
        apply(_t, _this, args) { record(name, args); throw new EvalError(name + " is blocked by CSP"); },
        construct(_t, args) { record(name, args); throw new EvalError(name + " is blocked by CSP"); },
      });
      const kinds = [
        ["Function", Function],
        ["AsyncFunction", (async function () {}).constructor],
        ["GeneratorFunction", (function* () {}).constructor],
        ["AsyncGeneratorFunction", (async function* () {}).constructor],
      ];
      for (const [name, ctor] of kinds) {
        const trapped = trap(name, ctor);
        Object.defineProperty(ctor.prototype, "constructor", { value: trapped, writable: true, configurable: true });
        if (name === "Function") globalThis.Function = trapped;
      }
      globalThis.eval = trap("eval", globalThis.eval);
    })()`,
    context,
  );
  return { context, dynamicCode };
}

const TOKEN = "Server-Session-Token_0123456789abcdefghijklm";

async function runBundle(cardSource, verifiedDraftId, csrfToken = TOKEN) {
  const { document, target } = runPage(cardSource, verifiedDraftId, csrfToken);
  const { context, dynamicCode } = trappedContext();
  const errors = [];
  const window = vm.runInContext("globalThis", context);

  class HTMLElement {}
  class HTMLIFrameElement {}
  Object.assign(window, {
    window,
    self: window,
    document,
    navigator: { userAgent: "node-vm-test" },
    location: { href: "http://localhost/agent/runs/1", protocol: "http:", host: "localhost" },
    HTMLElement,
    HTMLIFrameElement,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    setImmediate,
    clearImmediate,
    queueMicrotask,
    MessageChannel,
    performance,
    reportError: (error) => errors.push(error),
    console: {
      ...console,
      error: (...args) => errors.push(args.map(String).join(" ")),
      warn: () => {},
    },
    addEventListener: () => {},
    removeEventListener: () => {},
    getComputedStyle: () => ({}),
    getSelection: () => null,
  });
  document.defaultView = window;

  vm.runInContext(BUNDLE, context, { filename: "openui-card.js" });

  // React renders on the scheduler (setImmediate in Node); give it a few turns.
  for (let i = 0; i < 50 && !target.innerHTML.includes("<section"); i++) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  for (let i = 0; i < 10; i++) await new Promise((resolve) => setImmediate(resolve));
  return { html: target.innerHTML, fields: formFields(target), dynamicCode, errors };
}

/** What each <form> in the card would submit: [{ action, fields: [[name, value], ...] }]. */
function formFields(root) {
  const forms = [];
  const inputs = (node) =>
    node.childNodes.flatMap((c) => (c.nodeType !== ELEMENT ? [] : c.localName === "input" ? [c] : inputs(c)));
  const walk = (node) => {
    for (const child of node.childNodes) {
      if (child.nodeType !== ELEMENT) continue;
      if (child.localName === "form") {
        forms.push({ action: child.getAttribute("action"), fields: inputs(child).map((i) => [i.name, i.value]) });
      } else {
        walk(child);
      }
    }
  };
  walk(root);
  return forms;
}

test("the trap records zod's eval probe and the other string-to-code paths", () => {
  const { context, dynamicCode } = trappedContext();
  const probes = [
    // zod's allowsEval probe, as it appears in the bundle
    'try{let e=Function;return new e(""),!0}catch{return!1}',
    'try{return (function(){}).constructor("return 1")(),!0}catch{return!1}',
    'try{return (async function(){}).constructor("")}catch{return!1}',
    'try{return eval("1")}catch{return!1}',
  ];
  for (const probe of probes) {
    assert.equal(vm.runInContext(`(() => {${probe}})()`, context), false, probe);
  }
  assert.deepEqual(
    dynamicCode.map((c) => c.name),
    ["Function", "Function", "AsyncFunction", "eval"],
  );
});

test("the built bundle renders the scripted card without building code from strings", async () => {
  const { html, fields, dynamicCode, errors } = await runBundle(SCRIPTED, "7");
  for (const text of ["Draft purchase order #7", "pending_approval", "13,000 kg", "37,050 EUR"]) {
    assert.ok(html.includes(text), `card shows ${text}: ${html.slice(0, 300)}`);
  }
  assert.match(html, /<form[^>]* action="\/agent\/drafts\/7\/approve"/);
  // The built bundle takes the token from data-csrf-token and adds it as the one field.
  const inputs = html.match(/<input[^>]*>/g) ?? [];
  assert.equal(inputs.length, 1);
  assert.match(inputs[0], /type="hidden"/);
  assert.deepEqual(fields, [{ action: "/agent/drafts/7/approve", fields: [["csrf_token", TOKEN]] }]);
  assert.deepEqual(
    dynamicCode.map((c) => `${c.name}(${c.args.join(", ")})\n${c.stack}`),
    [],
    "no Function/eval call, so no CSP violation report",
  );
  assert.deepEqual(errors, []);
});

test("the built bundle ignores a token in model output and needs the page's token", async () => {
  const forged = [
    'root = Card("x", [a, b])',
    'a = RequestApproval(7, "model-token-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")',
    'b = Text("csrf_token=model-token-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")',
  ].join("\n");
  const { html, fields } = await runBundle(forged, "7");
  assert.ok(fields.length >= 1, html.slice(0, 300));
  for (const form of fields) {
    assert.deepEqual(form, { action: "/agent/drafts/7/approve", fields: [["csrf_token", TOKEN]] });
  }
  assert.doesNotMatch(html, /value="model-token/);

  for (const bad of ["", "short", `${TOKEN}"><b>`]) {
    const { html: noToken } = await runBundle(SCRIPTED, "7", bad);
    assert.ok(noToken.includes("<section"), noToken.slice(0, 300));
    assert.doesNotMatch(noToken, /<form|<input/, bad);
  }
});

test("a forged card does not reach a Function/eval path either", async () => {
  const forged = [
    'root = Card("x", [a, b, c, d])',
    'a = Mutation("approve_po", {draft_id: 7})',
    'b = Query("get_inventory", {}, [])',
    'c = Button("Open", @OpenUrl("javascript:alert(1)"))',
    'd = RequestApproval("7")',
  ].join("\n");
  const { html, dynamicCode } = await runBundle(forged, "7");
  assert.ok(html.includes("<section"), html.slice(0, 300));
  assert.doesNotMatch(html, /<form|javascript:/);
  assert.deepEqual(dynamicCode.map((c) => c.name), []);
});
