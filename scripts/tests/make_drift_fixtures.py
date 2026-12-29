#!/usr/bin/env python3
"""Regenerate the drift fixtures under scripts/tests/fixtures/.

Run this after a Zensical upgrade, once the anchors in scripts/search/
patch_worker.py have been re-derived against the new bundle:

  make build                      # or at least: make patch-search
  uv run scripts/tests/make_drift_fixtures.py

Each fixture is a deliberately broken variant of the build inputs. The guard
test (scripts/tests/test_search_patch_guards.py) asserts that every one of them
still makes the guards fail, so a guard that stops checking anything is caught.

  worker.drifted.min.js   the pristine worker with the plugin list reordered:
                          the capture-plugin anchor no longer occurs, so the
                          anchor audit must name it and refuse to write output.
  worker.silent.min.js    the real patch, but with the bundle's internal
                          dictionary helper renamed (Pt -> PtRenamed): the tier
                          sort throws on every query and the chunk's own catch
                          swallows it. Only the __tierErrors recorder makes this
                          visible, which is what the guard's corpus check is for.
  worker.wrongslot.min.js the real patch, but with the tier sort registered
                          AFTER the pagination plugin instead of before it: it
                          can still reorder the hits already on page 1, but can
                          never change which hits are on it.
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

# pristine worker -> drifted: the plugins are reordered, so the anchor that says
# "capture the raw query first" is gone.
DRIFT_SWAP = (
    ("plugins:[...e?[Re(e)]:[],le(),ce(),ae(", "plugins:[le(),...e?[Re(e)]:[],ce(),ae("),
)
# real chunk -> silently broken: the dictionary lookup calls a helper that does
# not exist in the bundle, so every tier computation throws.
SILENT_SWAP = ("r.index.get(Pt(d))", "r.index.get(PtRenamed(d))")
# real patch -> wrong slot: the sort runs after the page has been cut.
PAGE_ANCHOR = "we({handler:Me,size:10})"
WRONG_SLOT = ("__tierOrder()," + PAGE_ANCHOR, PAGE_ANCHOR + ",__tierOrder()")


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
        (SILENT_SWAP[0], chunk),
        (PAGE_ANCHOR, pristine),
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

    silent_chunk = chunk.replace(SILENT_SWAP[0], SILENT_SWAP[1], 1)
    write("worker.silent.min.js", patcher.patch(pristine, silent_chunk))

    patched = patcher.patch(pristine, chunk)
    wrongslot = patched.replace(WRONG_SLOT[0], WRONG_SLOT[1], 1)
    if wrongslot == patched:
        print("error: could not move the tier sort after pagination", file=sys.stderr)
        return 1
    write("worker.wrongslot.min.js", wrongslot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
