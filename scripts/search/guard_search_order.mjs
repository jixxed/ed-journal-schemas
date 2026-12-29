// Build-time behavioural guard for the search worker patch.
//
// The anchor audit in patch_worker.py proves the patch was APPLIED; this proves
// it is EFFECTIVE, on the search index the site is about to ship. It boots the
// pristine worker and the patched worker side by side in a worker-like context
// and checks, on the real index:
//
//   1. NO HIT IS LOST. Every page the shipped worker found for a query, the
//      patched worker still finds (compared over the whole result set, not just
//      the visible page). Recall may grow - that is the point of the patch - it
//      may never shrink.
//   2. THE ORDERING RULE HOLDS: exact > prefix > infix > spelling correction.
//      Measured two ways: the sort's own tier never decreases across a page
//      boundary (which also proves the sort runs before pagination cuts the page),
//      and, judged from the VISIBLE title/path text rather than from the engine,
//      a weaker kind of match never sits above a stronger one.
//   3. THE MARK STILL COVERS WHAT THE READER TYPED. Checked per WORD, on every
//      page-1 row: any stretch of the title that the shipped worker marked and
//      that is a query word must still be marked after the patch (a query word
//      may be marked more narrowly, never less), an interior match must be marked
//      on exactly the characters typed, no mark may fall inside hidden content,
//      and the seventeen full-title queries that a flat query-value rebuild once
//      truncated are asserted by name.
//   4. THE SWALLOWED-ERROR RECORDER STAYED SILENT over every query, so the patch
//      cannot be degrading to unpatched behaviour behind its own catch.
//
// Plus the checks that keep the patch honest rather than merely plausible: the
// infix stage must actually add hits (an anchor in the wrong slot would add
// none), the flagship case must hold, the work cap must be live, the sort marker
// must never reach the browser, and the corpus must be big enough to conclude.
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
import { eventPages as eventPagesOf, interiorFragments, realQueries, stripTags } from "./corpus.mjs";
import { ask, boot, classOf, marksOf, parseHtml, rowsOf, weaker, wordsOf } from "./harness.mjs";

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
// the pagination anchor, used to build a variant that returns the whole result
// set at once so "no hit is lost" can be compared over everything, not page 1
const PAGE_ANCHOR = "we({handler:Me,size:10})";
const BIG_PAGE = "we({handler:Me,size:5000})";
// the work cap the chunk ships with, and the number of words used to prove it bites
const WORD_CAP = 8;

const bail = (msg) => { console.error(`SEARCH GUARD FAILED: ${msg}`); process.exit(1); };
let pendingQuery = null;

for (const [role, file] of [["index", INDEX], ["pristine worker", SHIP], ["patched worker", PATCHED]]) {
  if (!fs.existsSync(file)) {
    console.error(`error: no ${role} at ${file}\n  run \`make build\` (or at least \`make patch-search\`) first.`);
    process.exit(1);
  }
}

const failures = [];
const check = (ok, msg) => { if (!ok) failures.push(msg); };

const index = JSON.parse(fs.readFileSync(INDEX, "utf8"));
if (!Array.isArray(index.items) || index.items.length < MIN_INDEX_ITEMS) {
  bail(
    `the search index has ${Array.isArray(index.items) ? index.items.length : 0} documents, ` +
    `too few to judge - run \`make generate\` before \`make build\` (it writes the docs stub ` +
    `and card fragment for every schema), then build again`
  );
}

/* ---------------------------------------------------------------- searching */

function open(src) {
  return boot(src, index, {
    timeout: TIMEOUT,
    onTimeout: () => bail(`the worker never replied to ${pendingQuery === null ? "the index load" : JSON.stringify(pendingQuery)} within ${TIMEOUT}ms`),
  });
}

async function search(w, s, page) {
  pendingQuery = s;
  const r = await ask(w, s, page);
  if (r.type !== 3) {
    // a type-4 reply is the worker's own top-level catch: it could not answer at
    // all. Record it as a failure instead of aborting the guard, so the report
    // says which query broke the worker.
    check(false, `worker replied ${r.type} (not a result) to ${JSON.stringify(s)}`);
    return { total: -1, nextPage: null, rows: [] };
  }
  return {
    total: r.data.pagination?.total ?? 0,
    nextPage: r.data.pagination?.next,
    rows: rowsOf(index, r.data),
  };
}

/* ------------------------------------------------------------------ corpus */

const PROBES = ["craft", "contribution", "target", "drone", "kill", "join", "store", "system", "reward", "signal", "discard", "resources", "micro", "invite", "ships"];
const EDGES = ["", " ", "!", "...", "café", "日本語", "\u{1F680}", "craft".repeat(200), "engineercraft", "EngineerCraft"];

// Interior fragments of every event title: substrings that are NOT a prefix of
// the word they sit in. These are the queries the patch exists for, so they get
// their own corpus and their own pass/fail line. Both corpora come from
// scripts/search/corpus.mjs, the same source the performance check measures.
const eventPages = eventPagesOf(index);
const FRAGMENTS = interiorFragments(index);
const targetsFor = (q) => eventPages.filter((e) => e.title.includes(q)).map((e) => e.loc);

const corpus = new Set([...PROBES, ...EDGES, ...FRAGMENTS, ...realQueries(index)]);

/* ------------------------------------------------------------- mark fixtures
 * Every full event title typed as separate words. These are the highest-intent
 * queries a reader can type, and they are exactly the shape that breaks when the
 * infix stage rebuilds a query value so that one term is reachable from two
 * words: the shipped highlight then takes the mark length from the wrong word
 * ("supercruise exit" marked "Supe"). Seventeen of the site's 524 real queries
 * regressed that way in the prototype; they are pinned here so the class cannot
 * come back. worker.no-hlnarrow.min.js reproduces the same failure and the guard
 * test asserts these fixtures are named when it does.
 *
 * The last entry is the opposite direction: a mark that WIDENED. The match holds
 * both "buyand" and "module", both 6 characters, and a narrowing stage that picks
 * a term by length alone re-pins the range over "BuyAnd" to the word "module" -
 * "Buy" rendered as "BuyAnd". Pinned so a length-only attribution cannot return.
 */
const MARK_FIXTURES = [
  { q: "module buy", loc: "ModuleBuyAndStore/", marks: ["Module", "Buy"] },
  { q: "appliedto squadron", loc: "AppliedToSquadron/", marks: ["AppliedTo", "Squadron"] },
  { q: "delete suit loadout", loc: "DeleteSuitLoadout/", marks: ["Delete", "Suit", "Loadout"] },
  { q: "disbanded squadron", loc: "DisbandedSquadron/", marks: ["Disbanded", "Squadron"] },
  { q: "holoscreen hacked", loc: "HoloscreenHacked/", marks: ["Holoscreen", "Hacked"] },
  { q: "invitedto squadron", loc: "InvitedToSquadron/", marks: ["InvitedTo", "Squadron"] },
  { q: "joina crew", loc: "JoinACrew/", marks: ["JoinA", "Crew"] },
  { q: "kicked from squadron", loc: "KickedFromSquadron/", marks: ["Kicked", "From", "Squadron"] },
  { q: "powerplay voucher", loc: "PowerplayVoucher/", marks: ["Powerplay", "Voucher"] },
  { q: "prospected asteroid", loc: "ProspectedAsteroid/", marks: ["Prospected", "Asteroid"] },
  { q: "quita crew", loc: "QuitACrew/", marks: ["QuitA", "Crew"] },
  { q: "receive text", loc: "ReceiveText/", marks: ["Receive", "Text"] },
  { q: "rename suit loadout", loc: "RenameSuitLoadout/", marks: ["Rename", "Suit", "Loadout"] },
  { q: "scientific research", loc: "ScientificResearch/", marks: ["Scientific", "Research"] },
  { q: "searchand rescue", loc: "SearchAndRescue/", marks: ["SearchAnd", "Rescue"] },
  { q: "supercruise exit", loc: "SupercruiseExit/", marks: ["Supercruise", "Exit"] },
  { q: "technology broker", loc: "TechnologyBroker/", marks: ["Technology", "Broker"] },
  { q: "upgrade weapon", loc: "UpgradeWeapon/", marks: ["Upgrade", "Weapon"] },
];

/* ------------------------------------------------------------------- boots */

const baseSource = fs.readFileSync(SHIP, "utf8");
const patchedSource = fs.readFileSync(PATCHED, "utf8");
const base = open(baseSource); await base.ready;
const pat = open(patchedSource); await pat.ready;
// after the boots above, so a worker that never answers is reported as a timeout
// rather than as a missing anchor
for (const [role, src] of [["pristine", baseSource], ["patched", patchedSource]]) {
  if (src.split(PAGE_ANCHOR).length - 1 !== 1)
    bail(`the ${role} worker no longer contains ${PAGE_ANCHOR} exactly once - the page-size variant used to compare whole result sets cannot be built`);
}
// whole-result-set variants: the "no hit is lost" comparison must see every hit,
// not just the ten the page shows
const baseBig = open(baseSource.replace(PAGE_ANCHOR, BIG_PAGE)); await baseBig.ready;
const patBig = open(patchedSource.replace(PAGE_ANCHOR, BIG_PAGE)); await patBig.ready;

/* 1. no hit is lost, and the engine still answers.
      The same pair of whole result sets also carries the "no mark widens" sweep
      below: comparing whole result sets rather than page 1 means a row the tier
      sort moved between pages is still compared, and a widening on hit 40 is the
      same defect as one on hit 2. */

let lost = 0, lostQueries = 0, gained = 0, gainedQueries = 0;
let lostFrag = 0, gainedFrag = 0;
const fragSet = new Set(FRAGMENTS);

// (1d) no mark may WIDEN relative to the shipped worker. The per-word containment
//      check in section 3 cannot see a widening - a longer mark still covers
//      everything the shipped one did - so this asks the other question: is every
//      patched mark contained in a shipped one? A mark allowed to sit outside the
//      shipped marks must be a NEW interior highlight: the characters typed, and
//      strictly inside a word. That is the feature (a match the shipped worker
//      never made gets its own highlight), not a widening.
let wideCompared = 0, wideMarks = 0, wideRows = 0, newHighlights = 0;
const wideEx = [];
// A mark outside the shipped marks is only allowed if it spells exactly one of
// the words the reader typed - that is what an interior highlight is. It is not
// required to sit strictly inside a visible word: Zensical hides a <span> between
// CamelCase parts, so "air" in "RepairAll" is interior in the indexed term
// "repairall" while being a suffix of the visible word "Repair".
const typedWord = (words, text) => words.has(text);

for (const q of corpus) {
  const rowsB = (await search(baseBig, q)).rows;
  const rowsP = (await search(patBig, q)).rows;
  const a = rowsB.map((r) => r.loc), b = rowsP.map((r) => r.loc);
  const gone = a.filter((x) => !b.includes(x));
  const added = b.filter((x) => !a.includes(x));
  lost += gone.length; gained += added.length;
  if (gone.length) { lostQueries++; if (failures.length < 5) check(false, `${JSON.stringify(q)}: ${gone.length} hit(s) the shipped worker found are gone: ${gone.slice(0, 3)}`); }
  if (added.length) gainedQueries++;
  if (fragSet.has(q)) { lostFrag += gone.length; gainedFrag += added.length; }

  const words = new Set(wordsOf(q.toLowerCase()));
  const byId = new Map(rowsB.map((r) => [r.id, r]));
  for (const row of rowsP) {
    const bb = byId.get(row.id);
    if (!bb) continue;
    const mb = marksOf(bb), mp = marksOf(row);
    if (!mb.visibleMarks.length) continue;   // shipped marked nothing on this title at all
    wideCompared++;
    let bad = 0;
    for (const mk of mp.visibleMarks) {
      if (mb.visibleMarks.some((s) => mk.start >= s.start && mk.end <= s.end)) continue;
      const text = mk.text.trim().toLowerCase();
      if (typedWord(words, text)) { newHighlights++; continue; }
      bad++; wideMarks++;
    }
    if (bad && wideEx.length < 6)
      wideEx.push(`${JSON.stringify(q)} ${row.loc} shipped=${JSON.stringify(mb.visible)} patched=${JSON.stringify(mp.visibleMarks.map((m) => `${m.text}@${m.start}-${m.end}`))}`);
    if (bad) wideRows++;
  }
}
check(lost === 0, `${lost} hit(s) across ${lostQueries} query(ies) were found by the shipped worker and are missing after the patch`);
check(wideMarks === 0, `${wideMarks} mark(s) on ${wideRows} row(s) are wider than anything the shipped worker marked and are not a new interior highlight: ${wideEx.join(" | ")}`);

/* 2. the ordering rule, judged on the visible title/path text */

let invBase = 0, invPat = 0, invPatQueries = 0, fuzzyAbovePat = 0;
let invFragPat = 0, invFragBase = 0;
const invExamples = [];
let fragFound = 0, fragTop1 = 0, fragTop1Excused = 0, fragRankSum = 0, fragMissing = [], fragNotTop = [];
for (const q of corpus) {
  const query = q.toLowerCase();
  const rows = (await search(pat, q)).rows;
  const cls = rows.map((r) => classOf(r, query));
  let inv = 0;
  for (let i = 0; i < cls.length; i++)
    for (let j = i + 1; j < cls.length; j++)
      if (weaker(cls[i], cls[j])) {
        inv++;
        if (cls[i] === "fuzzy") fuzzyAbovePat++;
        if (invExamples.length < 6) invExamples.push(`${JSON.stringify(q)}: ${cls[i]} #${i + 1} ${rows[i].loc} above ${cls[j]} #${j + 1} ${rows[j].loc}`);
      }
  invPat += inv;
  if (inv) invPatQueries++;
  if (fragSet.has(q)) invFragPat += inv;

  const rowsB = (await search(base, q)).rows;
  const clsB = rowsB.map((r) => classOf(r, query));
  let invB = 0;
  for (let i = 0; i < clsB.length; i++)
    for (let j = i + 1; j < clsB.length; j++)
      if (weaker(clsB[i], clsB[j])) invB++;
  invBase += invB;
  if (fragSet.has(q)) invFragBase += invB;

  // the fragment corpus is the product requirement stated directly: the page that
  // literally contains what was typed has to be on page 1, and usually at the top
  if (fragSet.has(q)) {
    const locs = targetsFor(query);
    if (locs.length) {
      const rank = rows.findIndex((r) => locs.includes(r.loc));
      if (rank === -1) fragMissing.push(q);
      else {
        fragFound++; fragRankSum += rank + 1;
        if (rank === 0) fragTop1++;
        else {
          // not #1 is only acceptable when everything above it is a STRONGER kind
          // of match - e.g. "man" is a prefix of "Materials" and only an interior
          // match of "Commander", so the prefix belongs first. Anything else is a
          // ranking the product owner would call wrong.
          const above = cls.slice(0, rank);
          const justified = above.every((c) => !weaker(c, cls[rank]));
          if (justified) fragTop1Excused++;
          else if (fragNotTop.length < 6) fragNotTop.push(`${JSON.stringify(q)}: target ${locs[0]} at #${rank + 1} (${cls[rank]}) under ${above.map((c, i) => `${c} ${rows[i].loc}`).join(", ")}`);
        }
      }
    }
  }
}
check(invFragPat === 0, `${invFragPat} ordering inversion(s) on the interior-fragment corpus (was ${invFragBase} before the patch): a weaker match outranks a stronger one`);
check(fuzzyAbovePat === 0, `${fuzzyAbovePat} spelling-correction row(s) ranked above a real match: ${invExamples.slice(0, 3).join(" | ")}`);
// asserted at zero, not with a margin: the shipped worker produces hundreds of
// these and the patch removes them all, so any non-zero count is a regression.
// The examples are printed in the failure message so it stays diagnosable.
check(invPat === 0, `${invPat} class inversions over the whole corpus (the shipped worker has ${invBase}) - e.g. ${invExamples.slice(0, 3).join(" | ")}`);
check(fragMissing.length === 0, `${fragMissing.length} of ${FRAGMENTS.length} interior fragments still do not put the page that contains them on page 1, e.g. ${fragMissing.slice(0, 6).join(", ")}`);
// the recall margin, asserted and printed: every fragment must be at #1 unless a
// strictly stronger kind of match legitimately sits in front of it
check(fragNotTop.length === 0, `${fragNotTop.length} interior fragment(s) put the target below a match that is not stronger than it: ${fragNotTop.join(" | ")}`);
check(fragTop1 + fragTop1Excused === fragFound, `only ${fragTop1} at #1 plus ${fragTop1Excused} excused = ${fragTop1 + fragTop1Excused} of ${fragFound} fragments accounted for`);

/* 3. the mark still covers what the reader typed */

// every text node of the raw title: a word that matches inside a tag is markup,
// not something a reader sees
function textNodes(raw, nodes = parseHtml(raw), out = []) {
  for (const n of nodes) { if (n.type === "text") out.push([n.start, n.end]); else textNodes(raw, n.children, out); }
  return out;
}
const coveredSet = (m) => {
  const s = new Set();
  for (const mk of m.visibleMarks) for (let i = mk.start; i < mk.end; i++) s.add(i);
  return s;
};
const spansCover = (covered, span) => {
  for (let i = span.start; i < span.end; i++) if (!covered.has(i)) return false;
  return true;
};
function wordOccurrences(raw, words) {
  const out = [], nodes = textNodes(raw), hay = raw.toLowerCase();
  for (const wd of words) {
    let i = 0;
    while ((i = hay.indexOf(wd, i)) !== -1) {
      const end = i + wd.length;
      if (nodes.some(([a, b]) => i >= a && end <= b)) out.push({ wd, start: i, end });
      i += 1;
    }
  }
  return out;
}

// (a) per word, on every page-1 row: a query word the shipped worker marked must
//     still be marked. The shipped row is looked up in its FULL result set, so a
//     row the tier sort moved between pages is still comparable.
let markRowsSeen = 0, markRows = 0, markPairs = 0, markOk = 0;
const markLost = [];
// (b) an interior match is marked on exactly the characters typed
let interiorRows = 0, exactMark = 0, wholeWord = 0, noMark = [];
let hiddenMarks = 0, hiddenRows = 0;
for (const q of corpus) {
  const query = q.toLowerCase();
  const words = wordsOf(query);
  const p1 = (await search(pat, q)).rows;
  const byId = new Map((await search(baseBig, q)).rows.map((r) => [r.id, r]));
  for (const row of p1) {
    markRowsSeen++;
    const mp = marksOf(row);
    if (mp.hidden.length) { hiddenMarks += mp.hidden.length; hiddenRows++; }
    const titleWords = wordsOf(row.title);
    // (b) the whole query sits strictly inside one visible title word
    if (words.length === 1 && titleWords.some((w) => w.includes(query) && !w.startsWith(query))) {
      interiorRows++;
      if (mp.visible.some((m) => m.toLowerCase() === query)) exactMark++;
      else if (mp.visible.some((m) => m.toLowerCase() !== query && wordsOf(m).some((w) => w.startsWith(query)))) wholeWord++;
      else noMark.push(`${JSON.stringify(q)} ${row.loc} marks=${JSON.stringify(mp.visible)}`);
    }
    if (!words.length) continue;
    const b = byId.get(row.id);
    if (!b) continue;
    markRows++;
    const cb = coveredSet(marksOf(b)), cp = coveredSet(mp);
    for (const occ of wordOccurrences(row.titleRaw, words)) {
      if (!spansCover(cb, occ)) continue;   // the shipped worker did not mark it either
      markPairs++;
      if (spansCover(cp, occ)) markOk++;
      else if (markLost.length < 6)
        markLost.push(`${JSON.stringify(q)} ${row.loc} word=${occ.wd} shipped=${JSON.stringify(marksOf(b).visible)} patched=${JSON.stringify(mp.visible)}`);
    }
  }
}
check(hiddenMarks === 0, `${hiddenMarks} highlight mark(s) fall inside hidden (display:none) content, on ${hiddenRows} row(s)`);
check(markOk === markPairs, `${markPairs - markOk} of ${markPairs} title stretches that the shipped worker marked and that are a query word are no longer marked: ${markLost.join(" | ")}`);
check(wholeWord === 0, `${wholeWord} interior match(es) still mark the whole word instead of the typed characters`);
check(exactMark === interiorRows, `${interiorRows - exactMark} of ${interiorRows} interior match(es) carry no mark covering exactly the typed characters, e.g. ${noMark.slice(0, 3).join(" | ")}`);

// (c) the seventeen full-title queries, by name
let fixturesOk = 0;
for (const fx of MARK_FIXTURES) {
  const rows = (await search(pat, fx.q)).rows;
  const row = rows.find((r) => r.loc === fx.loc);
  if (!row) { check(false, `mark fixture ${JSON.stringify(fx.q)}: ${fx.loc} is not on page 1 at all`); continue; }
  const marks = marksOf(row).visible.map((m) => m.toLowerCase());
  const missing = fx.marks.filter((m) => !marks.includes(m.toLowerCase()));
  if (missing.length) check(false, `mark fixture ${JSON.stringify(fx.q)}: ${fx.loc} marks ${JSON.stringify(marks)}, missing ${JSON.stringify(missing)}`);
  else fixturesOk++;
}
check(fixturesOk === MARK_FIXTURES.length, `only ${fixturesOk} of ${MARK_FIXTURES.length} full-title mark fixtures pass`);

/* 4. the flagship case, stated explicitly */

const craft = (await search(pat, "craft")).rows;
const ec = craft.findIndex((r) => r.loc === "EngineerCraft/");
check(ec === 0, `EngineerCraft/ is #${ec + 1} for "craft" (expected #1)`);
const raft = (await search(pat, "raft")).rows;
const raftEc = raft.findIndex((r) => r.loc === "EngineerCraft/");
check(raftEc !== -1, `EngineerCraft/ is not in the results for "raft" at all`);
if (raftEc !== -1) {
  check(classOf(raft[raftEc], "raft") === "infix", `"raft" finds EngineerCraft/ as ${classOf(raft[raftEc], "raft")} (expected an interior match)`);
  const marks = marksOf(raft[raftEc]);
  check(marks.visible.length === 1 && marks.visible[0].toLowerCase() === "raft",
    `the mark for "raft" on EngineerCraft/ is ${JSON.stringify(marks.visible)}, expected exactly ["raft"]`);
}

/* 5. the tier marker must never reach the browser: the shipped patch strips it,
      so the wire payload is byte-for-byte what it was before. */

check(craft.every((r) => r.tier === undefined), "__tier leaked into the worker's reply payload");

/* 6. the tier order must hold ACROSS pages, not just inside the visible page:
      the sort has to run before pagination cuts the page. Observed through a
      debug build that keeps the tier on the row (the shipped patch deletes it). */

const CLEANUP = "for(var k=0;k<n.length;k++)delete n[k].__tier";
if (!patchedSource.includes(CLEANUP))
  failures.push("shipped patch no longer strips __tier from the wire payload");
else {
  const debug = open(patchedSource.replace(CLEANUP, "for(var k=0;k<n.length;k++);"));
  await debug.ready;
  for (const q of ["craft", "target", "drone", "kill", "join", "store", "reward", "signal", "raft", "back"]) {
    const p1 = await search(debug, q);
    if (!p1.nextPage) continue;
    const p2 = await search(debug, q, p1.nextPage);
    const tiers = [...p1.rows, ...p2.rows].map((r) => r.tier);
    check(tiers.every((t) => typeof t === "number"), `${JSON.stringify(q)}: rows carry no tier - the patch is not running`);
    check(tiers.every((t, i) => i === 0 || tiers[i - 1] <= t), `${JSON.stringify(q)}: tier order breaks across the page boundary: ${tiers.join(",")}`);
  }
}

/* 7. the swallowed-error recorder must be part of the shipped chunk, otherwise
      the silence checked in 10 below proves nothing. */

for (const marker of ["function __tierRecord(", "catch(t){__tierRecord(t)}"])
  check(patchedSource.includes(marker), `shipped chunk no longer records swallowed errors (${marker} missing)`);

/* 8. the infix stage must be live and effective, and its work cap must be live.
      An infix plugin injected into a slot that never runs would pass every
      ordering check above while doing nothing. */

check(gainedFrag > 1000, `the interior-fragment corpus gained only ${gainedFrag} hits over the shipped worker - the infix stage is not adding matches`);
check(patchedSource.includes("var __infixWordCap=8;"), "the shipped chunk no longer carries the infix work cap");
{
  // A query with more words than the cap. The cap must bite (exactly WORD_CAP
  // dictionary scans, the rest refused), and the words past the cap must lose
  // nothing: the query still returns every page the shipped worker returns for it.
  const words12 = Array(6).fill("raft aft").join(" ");
  const before = { ...(patBig.stats() || {}) };
  const p = (await search(patBig, words12)).rows.map((r) => r.loc);
  const b = (await search(baseBig, words12)).rows.map((r) => r.loc);
  const after = patBig.stats() || {};
  const scans = (after.scans || 0) - (before.scans || 0);
  const capped = (after.capped || 0) - (before.capped || 0);
  const gone = b.filter((x) => !p.includes(x));
  check(scans === WORD_CAP, `a 12-word query ran ${scans} infix scans, expected exactly ${WORD_CAP} - the cap is not being enforced`);
  check(capped === 12 - WORD_CAP, `a 12-word query refused ${capped} word(s), expected ${12 - WORD_CAP}`);
  check(gone.length === 0, `the 12-word query lost ${gone.length} hit(s) the shipped worker found: ${gone.slice(0, 3)}`);
}

/* 9. the sort must run BEFORE pagination cuts the page. A sort that runs after
      the cut can reorder the hits already on page 1 but can never change which
      hits are on it, so at least a few queries must show a changed page-1 set. */

const samePage = (a, b) => a.length === b.length && a.every((r) => b.some((x) => x.loc === r.loc));
let membershipChanged = 0;
for (const q of corpus) {
  const b = await search(base, q), p = await search(pat, q);
  if (!samePage(b.rows, p.rows)) membershipChanged++;
}
check(membershipChanged >= 3, `only ${membershipChanged} of ${corpus.size} corpus queries change which hits are on page 1 - the patch is not running before the page is cut`);

/* 10. the recorder stayed silent over every query above. */

const swallowed = pat.errors();
check(swallowed.length === 0, `the patch swallowed ${swallowed.length} internal error(s) over ${corpus.size} queries: ${swallowed.slice(0, 5).join(" | ")}`);

const summary = {
  corpusQueries: corpus.size,
  fragments: FRAGMENTS.length,
  hitsLost: lost,
  hitsLostQueries: lostQueries,
  hitsGained: gained,
  hitsGainedQueries: gainedQueries,
  inversionsBase: invBase,
  inversionsPatched: invPat,
  inversionsPatchedQueries: invPatQueries,
  inversionsOnFragmentsBase: invFragBase,
  inversionsOnFragmentsPatched: invFragPat,
  fuzzyAboveRealMatch: fuzzyAbovePat,
  inversionExamples: invExamples,
  fragmentTargetOnPage1: `${fragFound}/${fragFound + fragMissing.length}`,
  fragmentTargetAt1: fragTop1,
  fragmentAvgRank: +(fragRankSum / Math.max(fragFound, 1)).toFixed(2),
  wideSweepRows: wideCompared,
  wideMarks: wideMarks,
  wideRows: wideRows,
  newInteriorHighlights: newHighlights,
  markPage1Rows: markRowsSeen,
  markRowsCompared: markRows,
  markedWordOccurrences: markPairs,
  marksStillCovered: markOk,
  interiorRows,
  fragmentTargetAt1Excused: fragTop1Excused,
  marksExact: exactMark,
  marksWholeWord: wholeWord,
  marksInHiddenText: hiddenMarks,
  markFixturesPassed: fixturesOk,
  markFixtures: MARK_FIXTURES.length,
  page1MembershipChanged: membershipChanged,
  infixStats: pat.stats(),
  swallowedErrors: swallowed.length,
  failures,
};

if (failures.length) {
  console.error(JSON.stringify(summary, null, 1));
  console.error("SEARCH GUARD FAILED - do not deploy");
  process.exit(1);
}
console.log(JSON.stringify({ ok: true, ...summary, failures: [] }));
