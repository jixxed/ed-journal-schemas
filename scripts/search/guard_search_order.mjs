// Build-time behavioural guard for the search worker tier patch.
//
// The anchor audit in patch_worker.py proves the patch was APPLIED; this proves
// it is EFFECTIVE, on the search index the site is about to ship. It boots the
// pristine worker and the patched worker side by side in a worker-like context
// and checks, on the real index:
//   1. the engine still answers, with the same number of hits as before;
//   2. exact word matches rank above prefix matches on page 1;
//   3. the flagship case (EngineerCraft is #1 for "craft");
//   4. the sort marker never reaches the browser (the wire payload is unchanged);
//   5. the tier order holds ACROSS the page boundary, i.e. the sort runs before
//      pagination cuts the page, and pages 1-2 hold the same set of hits;
//   6. the swallowed-error recorder is present in the shipped chunk;
//   7. over the whole query corpus (every title and word of the shipped index,
//      plus hostile inputs) the sort actually changes which hits land on page 1,
//      which is only possible if it runs before pagination cuts the page;
//   8. the recorder stayed silent over that corpus, so the patch cannot be
//      degrading to unpatched behaviour behind its own catch.
//
// Exit code 1 = do not deploy.
//
// Paths default to the repository layout (resolved relative to this file), so it
// runs the same way on Linux CI and Windows:
//   node scripts/search/guard_search_order.mjs \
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
// an index this small is a build that never ran `make generate`, not a real site
const MIN_INDEX_ITEMS = 50;

const bail = (msg) => { console.error(`SEARCH GUARD FAILED: ${msg}`); process.exit(1); };
let pendingQuery = null;

for (const [role, file] of [["index", INDEX], ["pristine worker", SHIP], ["patched worker", PATCHED]]) {
  if (!fs.existsSync(file)) {
    console.error(`error: no ${role} at ${file}\n  run \`make build\` (or at least \`make patch-search\`) first.`);
    process.exit(1);
  }
}

function boot(src, index) {
  const q = [], ws = [];
  const self = { postMessage: (m) => { const w = ws.shift(); if (w) w(m); else q.push(m); }, onmessage: null };
  const ctx = vm.createContext({ self, console, queueMicrotask, setTimeout, clearTimeout, setInterval, clearInterval, URL, URLSearchParams, TextEncoder, TextDecoder, structuredClone });
  vm.runInContext(src, ctx);
  ctx.__raw = JSON.stringify({ config: index.config, items: index.items });
  const data = vm.runInContext("JSON.parse(__raw)", ctx);
  delete ctx.__raw;
  const next = () => q.length ? Promise.resolve(q.shift()) : new Promise((resolve) => {
    const label = pendingQuery;
    const timer = setTimeout(() => {
      const at = ws.indexOf(waiter);
      if (at !== -1) ws.splice(at, 1);
      bail(`the worker never replied to ${label === null ? "the index load" : JSON.stringify(label)} within ${TIMEOUT}ms`);
    }, TIMEOUT);
    const waiter = (m) => { clearTimeout(timer); resolve(m); };
    ws.push(waiter);
  });
  self.onmessage({ data: { type: 0, data } });
  // what the patched chunk writes when its own catch() swallows an internal error
  const errors = () => self.__tierErrors || [];
  return { self, next, ready: next(), errors };
}

const index = JSON.parse(fs.readFileSync(INDEX, "utf8"));
if (!Array.isArray(index.items) || index.items.length < MIN_INDEX_ITEMS) {
  bail(
    `the search index has ${Array.isArray(index.items) ? index.items.length : 0} documents, ` +
    `too few to judge - run \`make generate\` before \`make build\` (it writes the docs stub ` +
    `and card fragment for every schema), then build again`
  );
}

function search(w, s, page) {
  const payload = { input: s, filter: { input: { type: "operator", data: { operator: "and", operands: [] } }, aggregation: { input: [{ type: "term", data: { field: "tags" } }] } } };
  if (page) payload.page = page;
  pendingQuery = s;
  w.self.onmessage({ data: { type: 2, data: payload } });
  return w.next().then((r) => {
    // a type-4 reply is the worker's own top-level catch: it could not answer at
    // all. Record it as a failure instead of aborting the guard, so the report
    // says which query broke the worker.
    if (r.type !== 3) {
      check(false, `worker replied ${r.type} (not a result) to ${JSON.stringify(s)}`);
      return { total: -1, nextPage: null, rows: [] };
    }
    return {
      total: r.data.pagination?.total ?? 0,
      nextPage: r.data.pagination?.next,
      rows: (r.data.items || []).map((row) => {
        const doc = index.items[row.id] || {};
        const m = (row.matches || []).find((x) => x.field === "title");
        const ranges = (((m || {}).value || {}).highlight || {}).ranges || [];
        const raw = String(doc.title ?? "");
        let kind = "none";
        for (const rg of ranges) {
          const word = raw.slice(rg.start, rg.end).toLowerCase();
          if (!word) continue;
          if (word === s.toLowerCase()) kind = "exact";
          else if (word.startsWith(s.toLowerCase()) && kind !== "exact") kind = "partial";
        }
        return { loc: doc.location ?? `#${row.id}`, kind, tier: row.__tier };
      }),
    };
  });
}

const base = boot(fs.readFileSync(SHIP, "utf8"), index); await base.ready;
const patchedSource = fs.readFileSync(PATCHED, "utf8");
const pat = boot(patchedSource, index); await pat.ready;

const failures = [];
const check = (ok, msg) => { if (!ok) failures.push(msg); };

// 1. the engine still answers, and answers with the same number of hits
for (const q of ["craft", "ammo", "cract", "ship", ""]) {
  const a = await search(base, q), b = await search(pat, q);
  check(a.total === b.total, `hit total for ${JSON.stringify(q)} changed: ${a.total} -> ${b.total}`);
  check(b.rows.length > 0 || a.rows.length === 0, `no results for ${JSON.stringify(q)} after the patch`);
}

// 2. the ordering rule holds on the probe queries that have both kinds on page 1
const PROBES = ["craft", "contribution", "target", "drone", "kill", "join", "store", "system", "reward", "signal", "discard", "resources", "micro", "invite", "ships"];
let graded = 0;
for (const q of PROBES) {
  const rows = (await search(pat, q)).rows;
  const ex = rows.findIndex((r) => r.kind === "exact");
  const pa = rows.findIndex((r) => r.kind === "partial");
  if (ex === -1 || pa === -1) continue;
  graded++;
  check(ex < pa, `${JSON.stringify(q)}: partial #${pa + 1} ${rows[pa].loc} still above exact #${ex + 1} ${rows[ex].loc}`);
}
check(graded >= 10, `only ${graded} probe queries exercise the rule - the index or the probe list changed, cannot conclude`);

// 3. the flagship case, stated explicitly
const craft = (await search(pat, "craft")).rows;
const ec = craft.findIndex((r) => r.loc === "EngineerCraft/");
check(ec === 0, `EngineerCraft/ is #${ec + 1} for "craft" (expected #1)`);

// 4. the tier marker must never reach the browser: the shipped patch strips it,
//    so the wire payload is byte-for-byte what it was before.
const craftRows = (await search(pat, "craft")).rows;
check(craftRows.every((r) => r.tier === undefined), "__tier leaked into the worker's reply payload");

// 5. the tier order must hold ACROSS pages, not just inside the visible page:
//    the sort has to run before pagination cuts the page. Observed through a
//    debug build that keeps the tier on the row (the shipped patch deletes it).
const CLEANUP = "for(var k=0;k<n.length;k++)delete n[k].__tier";
if (!patchedSource.includes(CLEANUP))
  failures.push("shipped patch no longer strips __tier from the wire payload");
else {
  const debug = boot(patchedSource.replace(CLEANUP, "for(var k=0;k<n.length;k++);"), index);
  await debug.ready;
  for (const q of ["craft", "target", "drone", "kill", "join", "store", "reward", "signal"]) {
    const p1 = await search(debug, q);
    if (!p1.nextPage) continue;
    const p2 = await search(debug, q, p1.nextPage);
    const tiers = [...p1.rows, ...p2.rows].map((r) => r.tier);
    check(tiers.every((t) => typeof t === "number"), `${JSON.stringify(q)}: rows carry no tier - the patch is not running`);
    check(tiers.every((t, i) => i === 0 || tiers[i - 1] <= t), `${JSON.stringify(q)}: tier order breaks across the page boundary: ${tiers.join(",")}`);
    const a = await search(base, q), a2 = await search(base, q, a.nextPage);
    const s1 = new Set([...a.rows, ...a2.rows].map((r) => r.loc));
    const s2 = new Set([...p1.rows, ...p2.rows].map((r) => r.loc));
    check(s1.size === s2.size && [...s1].every((x) => s2.has(x)), `${JSON.stringify(q)}: pages 1-2 hold different pages than the shipped worker`);
  }
}

// 6. the swallowed-error recorder must be part of the shipped chunk, otherwise
//    check 7 below proves nothing.
for (const marker of ["function __tierRecord(", "catch(t){__tierRecord(t)}"]) {
  check(patchedSource.includes(marker), `shipped chunk no longer records swallowed errors (${marker} missing)`);
}

// 7+8. the whole query corpus, built from the index itself: every title, every
//      word of every title, the probes and a few hostile inputs. Two things have
//      to hold over all of it:
//   7. the sort must run BEFORE pagination cuts the page. A sort that runs after
//      the cut can reorder the hits already on page 1 but can never change which
//      hits are on it, so at least a few queries must show a changed page-1 set.
//   8. the swallowed-error recorder must have stayed silent: every query the site
//      can receive has to run the tier sort without throwing.
const words = (title) => String(title ?? "").replace(/<[^>]*>/g, "").split(/[^\p{L}\p{N}]+/u).filter((w) => w.length >= 2);
const corpus = new Set(PROBES);
for (const item of index.items) {
  if (item.level !== 1) continue;
  const title = String(item.title ?? "").replace(/<[^>]*>/g, "");
  if (title) corpus.add(title.toLowerCase());
  for (const word of words(title)) corpus.add(word.toLowerCase());
}
for (const edge of ["", " ", "!", "...", "café", "日本語", "\u{1F680}", "craft".repeat(200), "engineercraft", "EngineerCraft"]) corpus.add(edge);

const samePage = (a, b) => a.length === b.length && a.every((r) => b.some((x) => x.loc === r.loc));
let membershipChanged = 0;
for (const q of corpus) {
  const b = await search(base, q), p = await search(pat, q);
  if (!samePage(b.rows, p.rows)) membershipChanged++;
}
check(membershipChanged >= 3, `only ${membershipChanged} of ${corpus.size} corpus queries change which hits are on page 1 - the tier sort is not running before the page is cut`);

const swallowed = pat.errors();
check(swallowed.length === 0, `the tier patch swallowed ${swallowed.length} internal error(s) over ${corpus.size} queries: ${swallowed.slice(0, 5).join(" | ")}`);

if (failures.length) {
  console.error(JSON.stringify({ probesGraded: graded, corpusQueries: corpus.size, page1MembershipChanged: membershipChanged, failures }, null, 1));
  console.error("SEARCH GUARD FAILED - do not deploy");
  process.exit(1);
}
console.log(JSON.stringify({
  ok: true,
  probesGraded: graded,
  corpusQueries: corpus.size,
  page1MembershipChanged: membershipChanged,
  swallowedErrors: 0,
  failures: [],
}));
