// Shared measurement harness for the search-worker checks: boots a Zensical
// search worker in a Node vm, drives its message protocol, and reads the result
// the way the page does. Kept separate from the guards so the guard, the
// performance check and the mark report all measure the same thing.
import vm from "node:vm";

export const stripTags = (s) => String(s ?? "").replace(/<[^>]*>/g, "");

// the message payload the page sends; rebuilt per query because the engine
// mutates the filter object it is handed
export const FILTER = () => ({
  input: { type: "operator", data: { operator: "and", operands: [] } },
  aggregation: { input: [{ type: "term", data: { field: "tags" } }] },
});

export function boot(src, index, { onTimeout = () => {}, timeout = 10000 } = {}) {
  const q = [], ws = [];
  const self = { postMessage: (m) => { const w = ws.shift(); if (w) w(m); else q.push(m); }, onmessage: null };
  const ctx = vm.createContext({ self, console, queueMicrotask, setTimeout, clearTimeout, setInterval, clearInterval, URL, URLSearchParams, TextEncoder, TextDecoder, structuredClone });
  try {
    vm.runInContext(src, ctx);
  } catch (e) {
    // a worker that does not even parse must fail the build with a reason, not a
    // stack trace out of the vm
    throw new Error(`the worker does not compile: ${e.message}`);
  }
  ctx.__raw = JSON.stringify({ config: index.config, items: index.items });
  const data = vm.runInContext("JSON.parse(__raw)", ctx);
  delete ctx.__raw;
  const next = () => q.length ? Promise.resolve(q.shift()) : new Promise((resolve) => {
    const waiter = (m) => { clearTimeout(timer); resolve(m); };
    const timer = setTimeout(() => {
      const at = ws.indexOf(waiter);
      if (at !== -1) ws.splice(at, 1);
      onTimeout();
    }, timeout);
    ws.push(waiter);
  });
  self.onmessage({ data: { type: 0, data } });
  return {
    self, next, ready: next(),
    // what the patched chunk writes when its own catch() swallows an internal error
    errors: () => self.__tierErrors || [],
    // what the infix stage reports about its own work (cap hits, marks narrowed)
    stats: () => self.__infixStats || null,
  };
}

export function ask(w, input, page) {
  const payload = { input, filter: FILTER() };
  if (page) payload.page = page;
  w.self.onmessage({ data: { type: 2, data: payload } });
  return w.next();
}

export function rowsOf(index, data) {
  return (data.items || []).map((row) => {
    const doc = index.items[row.id] || {};
    const m = (row.matches || []).find((x) => x.field === "title");
    return {
      loc: doc.location ?? `#${row.id}`,
      id: row.id,
      titleRaw: String(doc.title ?? ""),
      title: stripTags(doc.title),
      pathWords: wordsOf(...(doc.path || [])),
      ranges: (((m || {}).value || {}).highlight || {}).ranges || [],
      tier: row.__tier,
      row,
    };
  });
}

/* ------------------------------------------------- how a match is classified */

// Judged from the VISIBLE title/path text, never from what the engine did, so a
// claim about the ordering cannot be propped up by the very patch under test.
// A "word" is a run of letters/digits as a reader sees one: the titles in this
// index are CamelCase with markup inside them (`Modules[].Engineering`), and the
// markup is not part of the word - treating it as part of the word would call
// "Engineering" an interior match for "engineer" when a reader sees a prefix.
const WORD = /[\p{L}\p{N}]+/gu;
export function wordsOf(...texts) {
  const out = [];
  for (const t of texts) for (const m of String(t ?? "").match(WORD) || []) out.push(m.normalize("NFKD").toLowerCase());
  return out;
}
export const CLASS_ORDER = ["exact", "prefix", "infix", "fuzzy"];
export function classOf(row, q) {
  const ws = [...wordsOf(row.title), ...row.pathWords];
  if (ws.some((w) => w === q)) return "exact";
  if (ws.some((w) => w.startsWith(q))) return "prefix";
  if (ws.some((w) => w.includes(q))) return "infix";
  return "fuzzy";
}
export const weaker = (a, b) => CLASS_ORDER.indexOf(a) > CLASS_ORDER.indexOf(b);

/* ------------------------------------------------- how a mark is rendered */
// The bundle's own renderer, transcribed (no DOM needed - we only ask what the
// <mark> elements would say and whether they sit inside hidden content):
//   parseHtml   walks the raw title, text nodes keep their offsets in the RAW string
//   opSlice     slices a text run by the worker's highlight ranges
//   markText    a range renders as text.slice(start, min(end, start + value)),
//               except value -1 (spelling correction) which renders to `end`
//   marksOf     merges adjacent pieces into one <mark>, as the bundle's ys() does
export function parseHtml(raw) {
  const root = { children: [] };
  const stack = [root];
  let i = 0, textStart = 0;
  const flush = (end) => { if (end > textStart) stack[stack.length - 1].children.push({ type: "text", start: textStart, end }); };
  while (i < raw.length) {
    if (raw[i] === "<") {
      flush(i);
      const gt = raw.indexOf(">", i);
      if (gt === -1) { textStart = i; break; }
      const inner = raw.slice(i + 1, gt);
      if (inner.startsWith("/")) { if (stack.length > 1) stack.pop(); }
      else {
        const m = /^([a-zA-Z][\w-]*)/.exec(inner);
        if (m) {
          const attrs = {};
          for (const a of inner.slice(m[1].length).matchAll(/([\w-]+)\s*=\s*"([^"]*)"/g)) attrs[a[1]] = a[2];
          const el = { type: "el", tag: m[1], attrs, children: [] };
          stack[stack.length - 1].children.push(el);
          stack.push(el);
        }
      }
      i = gt + 1;
      textStart = i;
    } else i++;
  }
  flush(raw.length);
  return root.children;
}
export const isHiddenEl = (n) =>
  "hidden" in n.attrs || n.attrs["aria-hidden"] === "true" ||
  /display\s*:\s*none/i.test(n.attrs.style || "");
export function opSlice(text, ranges, from, to) {
  const out = [];
  let f = from;
  for (const rg of ranges) {
    if (rg.start > to) break;
    if (rg.end < f) continue;
    const p = Math.max(rg.start, from), d = Math.min(rg.end, to);
    // as the bundle writes it (it slices from `from`, not from the previous run)
    if (p > from) out.push({ kind: "plain", text: text.slice(from, p), start: from, end: p });
    out.push({ kind: "mark", start: p, end: (f = d), value: rg.value });
  }
  if (f < to) out.push({ kind: "plain", text: text.slice(f, to), start: f, end: to });
  return out;
}
export function markText(text, piece) {
  if (piece.start === piece.end) return null;
  const cut = piece.value === -1 ? piece.end : Math.min(piece.end, piece.start + piece.value);
  return { text: text.slice(piece.start, cut), suffix: text.slice(cut, piece.end) };
}
// visible/hidden marks for a row, as the page would show them: the mark text and
// the [start,end) offsets in the RAW title it covers, so a check can ask whether
// a mark covers a given stretch of the title and not just what it says
export function marksOf(row) {
  const visible = [], hidden = [];
  const collect = (out, text, ranges, from, to) => {
    const pieces = opSlice(text, ranges, from, to);
    let pending = [];
    const flush = () => {
      if (!pending.length) return;
      out.push({
        text: pending.map((p) => p.text).join(""),
        start: pending[0].start,
        end: pending[pending.length - 1].end,
      });
      pending = [];
    };
    pieces.forEach((piece, idx) => {
      if (piece.kind === "plain") {
        const next = pieces[idx + 1];
        if (pending.length && /^\s+$/.test(piece.text) && next && next.kind !== "plain")
          pending.push({ text: piece.text, start: piece.start ?? from, end: piece.end ?? to });
        else flush();
      } else {
        const h = markText(text, piece);
        if (h === null) return;
        pending.push({ text: h.text, start: piece.start, end: Math.min(piece.end, piece.value === -1 ? piece.end : piece.start + piece.value) });
        if (h.suffix.length) flush();
      }
    });
    flush();
  };
  const walk = (nodes, isHidden) => {
    for (const n of nodes) {
      if (n.type === "text") collect(isHidden ? hidden : visible, row.titleRaw, row.ranges, n.start, n.end);
      else walk(n.children, isHidden || isHiddenEl(n));
    }
  };
  walk(parseHtml(row.titleRaw), false);
  const texts = (list) => list.map((m) => m.text);
  return { visible: texts(visible), hidden: texts(hidden), visibleMarks: visible, hiddenMarks: hidden };
}
