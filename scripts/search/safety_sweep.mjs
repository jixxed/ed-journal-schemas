// Failure safety: the patched worker must never throw where the shipped one does
// not, and must never lose a hit the shipped one returns. It may return MORE hits
// - that is what interior matching is for - so the comparison is a superset check
// over the whole result set, not set identity.
// Covers empty input, single characters, non-ASCII, very long input, punctuation
// only, and malformed payloads.
//
// Every payload is cloned per query: the worker mutates the filter object it is
// handed, so a shared object makes every query after the first answer 0 hits in
// BOTH workers and the comparison proves nothing.
//
// Exit code 1 = the patch is not failure-safe, do not deploy. Paths default to
// the repository layout (resolved relative to this file):
//   node scripts/search/safety_sweep.mjs \
//     [--index site/search.json] [--worker .build/search.worker.pristine.min.js] \
//     [--patched .build/search.worker.patched.min.js]
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..");
const argv = process.argv.slice(2);
const opt = (k, d) => { const i = argv.indexOf("--" + k); return i === -1 ? d : argv[i + 1]; };
const at = (p) => (path.isAbsolute(p) ? p : path.resolve(REPO, p));
const INDEX = at(opt("index", path.join("site", "search.json")));
const SHIP = at(opt("worker", path.join(".build", "search.worker.pristine.min.js")));
const PATCHED = at(opt("patched", path.join(".build", "search.worker.patched.min.js")));
// a worker that never answers must fail the build, not hang it
const TIMEOUT = Number(opt("timeout", 10000));
const bail = (msg) => { console.error(`SAFETY SWEEP FAILED: ${msg}`); process.exit(1); };
let pendingLabel = null;

function boot(src, index) {
  const q = [], ws = [];
  const self = { postMessage: (m) => { const w = ws.shift(); if (w) w(m); else q.push(m); }, onmessage: null };
  const ctx = vm.createContext({
    self, console, queueMicrotask, setTimeout, clearTimeout, setInterval, clearInterval,
    URL, URLSearchParams, TextEncoder, TextDecoder, structuredClone,
  });
  // surface the error the worker swallows into its type-4 reply (diagnostics only)
  const instrumented = src.replace(
    /\.catch\(\(\)=>\{self\.postMessage\(\{type:4\}\)\}\)/,
    '.catch(e=>{__thrown=e; self.postMessage({type:4})})'
  );
  if (instrumented === src) throw new Error("error-handler anchor not found - re-derive harness");
  ctx.__thrown = null;
  vm.runInContext(instrumented, ctx);
  ctx.__raw = JSON.stringify({ config: index.config, items: index.items });
  const data = vm.runInContext("JSON.parse(__raw)", ctx);
  delete ctx.__raw;
  const next = () => q.length ? Promise.resolve(q.shift()) : new Promise((resolve) => {
    const label = pendingLabel;
    const timer = setTimeout(() => {
      const at = ws.indexOf(waiter);
      if (at !== -1) ws.splice(at, 1);
      bail(`the worker never replied to ${label ?? "the index load"} within ${TIMEOUT}ms`);
    }, TIMEOUT);
    const waiter = (m) => { clearTimeout(timer); resolve(m); };
    ws.push(waiter);
  });
  self.onmessage({ data: { type: 0, data } });
  return { self, next, ready: next(), ctx, err: () => ctx.__thrown };
}

const PAGE_ANCHOR = "we({handler:Me,size:10})";
const bigOf = (src) => {
  if (src.split(PAGE_ANCHOR).length !== 2) throw new Error("page anchor not unique");
  return src.replace(PAGE_ANCHOR, "we({handler:Me,size:5000})");
};

const index = JSON.parse(fs.readFileSync(INDEX, "utf8"));
const base = boot(fs.readFileSync(SHIP, "utf8"), index); await base.ready;
const pat = boot(fs.readFileSync(PATCHED, "utf8"), index); await pat.ready;
const baseBig = boot(bigOf(fs.readFileSync(SHIP, "utf8")), index); await baseBig.ready;
const patBig = boot(bigOf(fs.readFileSync(PATCHED, "utf8")), index); await patBig.ready;

const loc = (id) => index.items[id]?.location ?? `#${id}`;
async function run(w, payload) {
  pendingLabel = typeof payload?.input === "string" ? JSON.stringify(payload.input) : JSON.stringify(payload?.input ?? "(no input)");
  // clone per query: the worker rewrites the filter it is handed, and a payload
  // reused across queries makes every query after the first return 0 hits
  w.self.onmessage({ data: { type: 2, data: structuredClone(payload) } });
  const r = await w.next();
  if (r.type === 4) return { err: String(w.err() && w.err().message || "type 4") };
  if (r.type !== 3) return { err: "reply type " + r.type };
  return {
    ids: (r.data.items || []).map((x) => x.id),
    total: r.data.pagination?.total ?? (r.data.items || []).length,
  };
}
const filter = { input: { type: "operator", data: { operator: "and", operands: [] } }, aggregation: { input: [{ type: "term", data: { field: "tags" } }] } };

// ------------------------------------------------------------------ the inputs
const long1 = "craft".repeat(200);              // 1000 chars, one token
const long2 = "a".repeat(50000);               // 50k single token
const many = Array(500).fill("craft").join(" "); // 500 terms
const inputs = [
  "", " ", "   ", "\t", "\n", "\r\n",
  "a", "q", "9", "-", "_", ".", "0",
  "!", "!!!", "...", "()[]{}", "<>", "</>", "&&&", "'''", '"""', "\\", "/", "|", "*", "?", "%", "^", "$", "+", "=", ":", ",", ";",
  "<span>", "</span>", "<b>craft</b>", 'craft<span style="display:none"> </span>ammo',
  "café", "Ärger", "Ångström", "日本語", "中文", "한국어", "Ω", "ß", "ﬁ", "é", "é", "š",
  "\u{1F680}", "\u{1F680}\u{1F680}", "\u{1F1EF}\u{1F1F5}", "עברית", "العربية",
  "​", "﻿", "\u0000", "\u0001", "\u0007bell",
  long1, long2, many,
  "craft 123", "Craft", "CRAFT", "cRaFt", "cr@ft", "cr.ft", "cr-ft", "cr_ft", "cr/ft",
  "1".repeat(400), "9-9-9-9", "0.0.0", "e5", "E5",
  "craft craft craft", "ammo buy", "buy ammo and to of", "the a of",
  "engineercraft", "EngineerCraft", "ENGINEERCRAFT",
  "   craft   ", "\n\r craft \t\n",
  "craft".repeat(1) + "\u0000",
  "🚀craft", "craft🚀",
  // interior fragments: the inputs the infix stage exists for, plus the shapes
  // most likely to break a dictionary scan (2 chars, a fragment that matches
  // nothing, a fragment of a word that only appears inside markup, and queries
  // whose words overflow the infix work cap)
  "raft", "aft", "craf", "ft", "ngineer", "ackpac", "arcri", "omodul", "zzzq",
  "engineercraftcraft",
  "raft raft raft raft raft raft raft raft raft raft raft raft",
  Array(30).fill("aft").join(" "),
];

const payloads = [
  { label: "input missing", data: { filter } },
  { label: "input null", data: { input: null, filter } },
  { label: "input number", data: { input: 42, filter } },
  { label: "input object", data: { input: { nope: 1 }, filter } },
  { label: "input array", data: { input: ["craft"], filter } },
  { label: "no filter", data: { input: "craft" } },
  { label: "filter unknown field", data: { input: "craft", filter: { input: { type: "operator", data: { operator: "and", operands: [] } }, aggregation: { input: [{ type: "term", data: { field: "nope" } }] } } } },
  { label: "junk order directive", data: { input: "craft", filter, order: [{ type: "exact", data: { field: "title" } }] } },
  { label: "empty order directive", data: { input: "craft", filter, order: [] } },
  { label: "junk pipeline key", data: { input: "craft", filter, pipeline: ["lowercase"] } },
  { label: "pre-parsed input", data: { input: { type: "operator", data: { operator: "and", operands: [{ type: "value", data: { field: "*", value: "craft" } }] } }, filter } },
];

let n = 0, lost = 0, lostInputs = 0, gained = 0, orderChanged = 0, bothErr = 0, patchedOnlyErr = 0, shippedOnly = 0;
// the sweep is only worth running if it actually gets hits: a harness bug that
// hands the worker a poisoned payload makes every comparison trivially equal
let answered = 0, withHits = 0, totalHits = 0;
const problems = [];
// every hit the shipped worker returns must still be there, over the WHOLE result
// set; extra hits are the point of the patch, so they are counted, not failed on
function compare(label, sa, sb) {
  const missing = sa.filter((id) => !sb.includes(id));
  const extra = sb.filter((id) => !sa.includes(id));
  lost += missing.length; gained += extra.length;
  if (missing.length) { lostInputs++; problems.push(`${label}: LOST ${missing.length} hit(s) the shipped worker returns (${missing.length} of ${sa.length})`); }
}
for (const input of inputs) {
  const a = await run(base, { input, filter });
  const b = await run(pat, { input, filter });
  n++;
  const label = JSON.stringify(input.length > 40 ? input.slice(0, 24) + `...(${input.length} chars)` : input);
  if (a.err && b.err) { bothErr++; problems.push(`NOTE ${label}: both errored (${a.err})`); }
  else if (a.err && !b.err) problems.push(`${label}: shipped errored (${a.err}), patched did not`);
  else if (!a.err && b.err) { patchedOnlyErr++; problems.push(`${label}: PATCHED ERRORED (${b.err}), shipped fine`); }
  else {
    answered++;
    if (a.ids.length) { withHits++; totalHits += a.total ?? a.ids.length; }
    const fa = await run(baseBig, { input, filter }), fb = await run(patBig, { input, filter });
    const sa = [...fa.ids].sort((x, y) => x - y), sb = [...fb.ids].sort((x, y) => x - y);
    compare(label, sa, sb);
    if (a.ids.join() !== b.ids.join()) orderChanged++;
  }
}
for (const p of payloads) {
  const a = await run(base, p.data);
  const b = await run(pat, p.data);
  n++;
  if (a.err && b.err) { bothErr++; problems.push(`NOTE ${p.label}: both errored (${a.err})`); }
  else if (!a.err && b.err) { patchedOnlyErr++; problems.push(`${p.label}: PATCHED ERRORED (${b.err}), shipped fine`); }
  else if (a.err && !b.err) { shippedOnly++; problems.push(`${p.label}: shipped errored (${a.err}), patched did not`); }
  else {
    const sa = [...a.ids].sort((x, y) => x - y), sb = [...b.ids].sort((x, y) => x - y);
    compare(p.label, sa, sb);
    if (a.ids.join() !== b.ids.join()) orderChanged++;
  }
}
// the patch's own catch blocks must stay silent on hostile input too: a swallowed
// error means the patch stopped working without anything saying so
const swallowed = pat.ctx.self.__tierErrors || [];
const summary = {
  inputs: n,
  answered,
  inputsWithHits: withHits,
  totalHits,
  bothErrored: bothErr,
  patchedOnlyErrored: patchedOnlyErr,
  shippedOnlyErrored: problems.filter((p) => /shipped errored/.test(p)).length,
  hitsLost: lost,
  hitsLostInputs: lostInputs,
  hitsGained: gained,
  orderChanged,
  swallowedErrors: swallowed.length,
  problems,
};
console.log(JSON.stringify(summary, null, 1));

// the sweep itself must not be vacuous: if the shipped worker returns hits for
// almost none of the inputs, the payloads are not reaching the index
if (answered === 0 || withHits < 10 || totalHits < 100) {
  console.error(`SAFETY SWEEP NOT MEANINGFUL: ${answered} answered, ${withHits} with hits, ${totalHits} hits total`);
  process.exit(1);
}
if (patchedOnlyErr > 0 || lost > 0 || swallowed.length > 0) {
  console.error(`SAFETY SWEEP FAILED: the patch throws (${patchedOnlyErr}), loses hits (${lost}) or swallows internal errors (${swallowed.length}: ${swallowed.slice(0, 3).join(" | ")})`);
  process.exit(1);
}
