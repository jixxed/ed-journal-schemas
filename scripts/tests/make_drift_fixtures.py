#!/usr/bin/env python3
"""Regenerate the drift fixtures under scripts/tests/fixtures/.

Run this after a Zensical upgrade, once the anchors in scripts/search/
patch_worker.py have been re-derived against the new bundle:

  make build                      # or at least: make patch-search
  uv run scripts/tests/make_drift_fixtures.py

Each fixture is a deliberately broken variant of the build inputs. The guard
test (scripts/tests/test_search_patch_guards.py) asserts that every one of them
still makes the guards fail, so a guard that stops checking anything is caught.

  worker.drifted.min.js      the pristine worker with the plugin list reordered:
                             the capture-plugin anchor no longer occurs, so the
                             anchor audit must name it and refuse to write output.
  worker.drifted-infix.min.js
                             the same, for the infix anchor: the prefix/fuzzy/index
                             plugins are in a different order, so the audit must
                             name infix-plugin (and capture-plugin, whose needle
                             contains it).
  worker.drifted-hl.min.js   the highlight anchor alone has moved: the audit must
                             name hl-narrow and nothing else.
  worker.silent.min.js       the real patch, but with the bundle's internal
                             dictionary helper renamed (Pt -> PtRenamed): the tier
                             sort throws on every query and the chunk's own catch
                             swallows it. Only the __tierErrors recorder makes this
                             visible, which is what the guard's corpus check is for.
  worker.wrongslot.min.js    the real patch, but with the tier sort registered
                             AFTER the pagination plugin instead of before it: it
                             can still reorder the hits already on page 1, but can
                             never change which hits are on it.
  worker.no-infix.min.js     the real patch, but the infix stage is registered on a
                             hook the engine never calls for a query: it adds no
                             matches, so the guard's recall check must catch it.
  worker.no-hlnarrow.min.js  the real patch, but the mark-narrowing plugin is
                             registered on a hook that never runs: interior matches
                             come back marked as whole words.
  worker.losthits.min.js     the real patch, but the infix merge drops the prefix
                             matches it is supposed to carry over: hits the shipped
                             worker returns go missing.
  worker.slow.min.js         the real patch, plus a busy-wait on long queries: the
                             performance check must fail it.
  worker.slow40x.min.js      the real patch, plus a 40 ms busy-wait on SHORT queries:
                             a plain 40x per-keystroke regression on queries that
                             gain no hits, which the work-normalised performance
                             gate must still fail.
  worker.widehl.min.js       the real patch, but the highlight stage attributes a
                             range to a term by LENGTH alone again: "module buy" on
                             ModuleBuyAndStore/ marks "BuyAnd" instead of "Buy", and
                             the guard's no-mark-widens sweep must name it.
"""

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(HERE, "fixtures")

SPEC = importlib.util.spec_from_file_location(
    "patch_worker", os.path.join(REPO, "scripts", "search", "patch_worker.py")
)
patcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(patcher)

# pristine worker -> drifted: the fallback the plugin list spreads changed shape,
# so the anchor that says "capture the raw query first" is gone while the plugin
# trio further along (the infix anchor) is still intact.
DRIFT_SWAP = (
    ("plugins:[...e?[Re(e)]:[],le(),ce(),ae(", "plugins:[...e?[Re(e)]:[0],le(),ce(),ae("),
)
# the same drift, aimed at the infix anchor: the prefix (le) and fuzzy (ce) plugins
# swap places, so "insert the infix scan after both of them" no longer matches.
# The capture-plugin needle contains this one, so it drifts too - the audit has to
# name both.
DRIFT_INFIX_SWAP = ("le(),ce(),ae(", "ce(),le(),ae(")
# and the highlight anchor alone: the range-weight mapping gained a default, so the
# exact text the mark-narrowing plugin is inserted into has moved.
DRIFT_HL_SWAP = ("i.value=a[i.value]})})}})]})", "i.value=a[i.value]||0})})}})]})")
# real chunk -> silently broken: the dictionary lookup calls a helper that does
# not exist in the bundle, so every tier computation throws.
SILENT_SWAP = ("r.index.get(Pt(d))", "r.index.get(PtRenamed(d))")
# real patch -> wrong slot: the sort runs after the page has been cut.
PAGE_ANCHOR = "we({handler:Me,size:10})"
WRONG_SLOT = ("__tierOrder()," + PAGE_ANCHOR, PAGE_ANCHOR + ",__tierOrder()")
# real chunk -> the infix stage is registered on a hook the engine never calls when
# a query arrives, so it never adds a match (and never narrows a mark).
NO_INFIX_SWAP = ("onTextQuery(t,r,e){try{", "onTextQueryNeverCalled(t,r,e){try{")
# real chunk -> same for the mark-narrowing plugin: interior matches keep the
# whole-word mark the shipped worker produced.
NO_HL_SWAP = ('name:"hl-narrow",onTextResult(', 'name:"hl-narrow",onTextResultNeverCalled(')
# real chunk -> the infix merge forgets to carry the prefix matches over into the
# value it writes back, so pages the shipped worker found disappear. This is what
# the guard's "no hit is lost" invariant is for.
LOST_HITS_SWAP = ("have.add(k2);v.add(k2,g.value||1)", "have.add(k2)")
# real chunk -> slow on long queries only, so the performance check has something
# to catch without the fixture also slowing every other measurement.
SLOW_SWAP = (
    "function __tierApply(t,r,e){var l=t.query",
    "function __tierApply(t,r,e){if(__tierInput&&__tierInput.length>100)"
    "{var __t0=Date.now();while(Date.now()-__t0<40);}var l=t.query",
)
# real chunk -> a flat 40 ms on every SHORT query. These are the queries that gain
# no extra hits, so the performance gate's work allowance is just its ratio: this is
# the plain 40x per-keystroke regression the gate must not normalise away.
SLOW_40X_SWAP = (
    "function __tierApply(t,r,e){var l=t.query",
    "function __tierApply(t,r,e){if(__tierInput&&__tierInput.length<=6)"
    "{var __t0=Date.now();while(Date.now()-__t0<40);}var l=t.query",
)
# real chunk -> the highlight stage no longer requires every candidate term to
# agree: it takes the longest word found across all terms of the right length, so
# on a match holding both "buyand" and "module" the range over "BuyAnd" is re-pinned
# to the word "module" and the mark widens from "Buy" to "BuyAnd".
WIDE_HL_SWAP = (
    "else if(pick.off!==best.off||pick.len!==best.len){amb=true;break}",
    "else if(best.len>pick.len)pick=best;",
)


def write(name, text):
    path = os.path.join(FIXTURES, name)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    print(f"wrote {os.path.relpath(path, REPO)} ({len(text.encode('utf-8'))} bytes)")


def main(argv):
    pristine_path = argv[1] if len(argv) > 1 else os.path.join(REPO, ".build", "search.worker.pristine.min.js")
    chunk_path = argv[2] if len(argv) > 2 else os.path.join(REPO, "scripts", "search", "tier_patch.js")
    if not os.path.exists(pristine_path):
        print(
            f"error: no pristine worker at {pristine_path}\n"
            f"  run `make patch-search` first (it keeps an unpatched copy there).",
            file=sys.stderr,
        )
        return 1
    pristine = open(pristine_path, encoding="utf-8").read()
    chunk = open(chunk_path, encoding="utf-8").read()

    # every needle the fixtures are built by mutating must still be unique
    for needle, where in (
        (DRIFT_SWAP[0][0], pristine),
        (DRIFT_INFIX_SWAP[0], pristine),
        (DRIFT_HL_SWAP[0], pristine),
        (SILENT_SWAP[0], chunk),
        (PAGE_ANCHOR, pristine),
        (NO_INFIX_SWAP[0], chunk),
        (NO_HL_SWAP[0], chunk),
        (LOST_HITS_SWAP[0], chunk),
        (SLOW_SWAP[0], chunk),
        (SLOW_40X_SWAP[0], chunk),
        (WIDE_HL_SWAP[0], chunk),
    ):
        if where.count(needle) != 1:
            print(f"error: {needle!r} occurred {where.count(needle)} time(s), expected 1; "
                  f"the anchors need re-deriving before the fixtures can be regenerated.",
                  file=sys.stderr)
            return 1

    drifted = pristine
    for needle, replacement in DRIFT_SWAP:
        drifted = drifted.replace(needle, replacement, 1)
    write("worker.drifted.min.js", drifted)

    drifted_infix = pristine.replace(DRIFT_INFIX_SWAP[0], DRIFT_INFIX_SWAP[1], 1)
    write("worker.drifted-infix.min.js", drifted_infix)

    drifted_hl = pristine.replace(DRIFT_HL_SWAP[0], DRIFT_HL_SWAP[1], 1)
    write("worker.drifted-hl.min.js", drifted_hl)

    silent_chunk = chunk.replace(SILENT_SWAP[0], SILENT_SWAP[1], 1)
    write("worker.silent.min.js", patcher.patch(pristine, silent_chunk))

    patched = patcher.patch(pristine, chunk)
    wrongslot = patched.replace(WRONG_SLOT[0], WRONG_SLOT[1], 1)
    if wrongslot == patched:
        print("error: could not move the tier sort after pagination", file=sys.stderr)
        return 1
    write("worker.wrongslot.min.js", wrongslot)

    no_infix_chunk = chunk.replace(NO_INFIX_SWAP[0], NO_INFIX_SWAP[1], 1)
    write("worker.no-infix.min.js", patcher.patch(pristine, no_infix_chunk))

    no_hl_chunk = chunk.replace(NO_HL_SWAP[0], NO_HL_SWAP[1], 1)
    write("worker.no-hlnarrow.min.js", patcher.patch(pristine, no_hl_chunk))

    lost_hits_chunk = chunk.replace(LOST_HITS_SWAP[0], LOST_HITS_SWAP[1], 1)
    write("worker.losthits.min.js", patcher.patch(pristine, lost_hits_chunk))

    slow_chunk = chunk.replace(SLOW_SWAP[0], SLOW_SWAP[1], 1)
    write("worker.slow.min.js", patcher.patch(pristine, slow_chunk))

    slow40x_chunk = chunk.replace(SLOW_40X_SWAP[0], SLOW_40X_SWAP[1], 1)
    write("worker.slow40x.min.js", patcher.patch(pristine, slow40x_chunk))

    wide_hl_chunk = chunk.replace(WIDE_HL_SWAP[0], WIDE_HL_SWAP[1], 1)
    write("worker.widehl.min.js", patcher.patch(pristine, wide_hl_chunk))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
