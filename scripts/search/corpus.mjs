// Query corpora for the search-worker harnesses, built from the shipped index so
// they follow the docs instead of drifting away from them.
//
//   realQueries()      - every event page title and every word of one: what the
//                        site's own readers type
//   interiorFragments() - substrings that sit INSIDE an event title rather than at
//                        its start: the queries the infix stage exists for
export const stripTags = (s) => String(s ?? "").replace(/<[^>]*>/g, "");

export function realQueries(index) {
  const out = new Set();
  for (const item of index.items) {
    if (item.level !== 1) continue;
    const title = stripTags(item.title);
    if (title) out.add(title.toLowerCase());
    for (const w of stripTags(title).split(/[^\p{L}\p{N}]+/u)) if (w.length >= 2) out.add(w.toLowerCase());
  }
  return [...out];
}

export function eventPages(index) {
  return index.items.filter((i) => i.level === 1)
    .map((i) => ({ loc: i.location, name: stripTags(i.title), title: stripTags(i.title).toLowerCase() }));
}

export function interiorFragments(index) {
  const frag = new Set();
  for (const page of eventPages(index)) {
    const name = page.name;
    const n = name.toLowerCase();
    if (!/^[a-z0-9]+$/.test(n)) continue;
    for (let off = 1; off <= 3; off++)
      for (const len of [3, 4, 5, 6])
        if (off + len <= n.length) frag.add(n.slice(off, off + len));
    for (const part of name.match(/[A-Z][a-z0-9]*/g) || []) {
      const p = part.toLowerCase();
      if (p.length >= 4) frag.add(p.slice(1));
      if (p.length >= 6) frag.add(p.slice(2));
    }
  }
  return [...frag].sort();
}
