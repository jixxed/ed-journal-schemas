#!/usr/bin/env python3
"""Build-time patch of Zensical's shipped search worker: match-tier ordering.

The patch (scripts/search/tier_patch.js) orders search results: exact word
matches first, then prefix matches, then spelling-correction matches, and pushes
matches that only hit body text below matches that hit the title or the path.

Usage (paths are relative to wherever the build put things; the Makefile passes
them):
  patch_worker.py patch   <worker.min.js> <out.min.js>
  patch_worker.py deploy  <site-dir> <out.min.js> [--pristine <worker.min.js>]
  patch_worker.py check   <worker.min.js>               # anchor audit only

Every anchor must be present EXACTLY ONCE. Anything else is a hard build failure
(exit 1) - the build never produces an un-patched or half-patched worker, and a
failed patch never leaves an output file behind.

`deploy` refuses (exit 1, site untouched) unless: the worker in the site hashes to
the name it is filed under, it is the exact file the patched one was built from,
the anchor audit passes against the site's own worker, and the behavioural guard
passes against that worker and the `search.json` inside the site being deployed.
It then installs the
new bytes, rewrites every reference in every file type, and only deletes the
superseded worker once no reference points at it. The final scan covers every
file under the site directory, byte-wise, so a stale reference in any generated
format is a build failure.

The patched worker records any internal error it swallows into `__tierErrors` on
the worker global, so a runtime error cannot degrade to unpatched behaviour
invisibly: scripts/search/guard_search_order.mjs asserts that global stays empty
over the query corpus, and scripts/tests/test_search_patch_guards.py proves it
catches a worker that fails silently (scripts/tests/fixtures/worker.silent.min.js).
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
# the behavioural guard, re-run from inside `deploy` so it cannot be skipped
GUARD = os.path.join(HERE, "guard_search_order.mjs")
# Zensical's worker name, matched byte-wise when scanning the built site (every
# file type) and as text when matching file names
WORKER_NAME = re.compile(rb"search\.[0-9a-f]{8}\.min\.js")
WORKER_NAME_STR = re.compile(r"search\.[0-9a-f]{8}\.min\.js")

# (what we look for, what we put in, why this anchor is the one to trust)
ANCHORS = [
    (
        "definitions",
        "var J=null;function Se(t){",
        lambda hit, chunk: chunk + hit,
        "the worker's own entry-point declaration: the last declaration in the "
        "module scope, so the injected helpers are in scope for the plugin list",
    ),
    (
        "capture-plugin",
        "plugins:[...e?[Re(e)]:[],le(),ce(),ae(",
        lambda hit, chunk: 'plugins:[__tierCapture(),...e?[Re(e)]:[],le(),ce(),ae(',
        "the plugin list, first slot: onTextQuery of this plugin runs before the "
        "expansion/fuzzy plugins rewrite the query, so the raw input is still there",
    ),
    (
        "order-plugin",
        "we({handler:Me,size:10})",
        lambda hit, chunk: "__tierOrder()," + hit,
        "the pagination plugin: the tier sort must run after the order plugin's "
        "sort and before the page is cut",
    ),
]


class AnchorDrift(Exception):
    """An anchor is missing or ambiguous: the bundle is not the one this patch was
    written against. Never guess - fail the build."""


def audit(src):
    report = []
    for name, needle, _, why in ANCHORS:
        count = src.count(needle)
        if count != 1:
            raise AnchorDrift(
                f"anchor {name!r} occurred {count} time(s), expected exactly 1.\n"
                f"  needle: {needle}\n  why: {why}\n"
                f"  the worker bundle changed shape; re-derive the patch against "
                f"this release before shipping it."
            )
        report.append((name, count, needle))
    return report


def patch(src, chunk):
    audit(src)
    if "__TIER_MODE__" in chunk or "__tierMode" in chunk:
        raise AnchorDrift(
            "the chunk still carries the mode switch; only one tier rule is shipped, "
            "and a branch the build never runs must not be in the deployed worker"
        )
    out = src
    for _name, needle, build, _why in ANCHORS:
        out = out.replace(needle, build(needle, chunk), 1)
        chunk = ""  # the chunk is only injected once, at the definitions anchor
    markers = (
        "plugins:[__tierCapture(),",
        "__tierOrder(),we({handler:Me",
        "function __tierApply(",
        # the swallowed-error recorder: without it a runtime error in the tier
        # sort would degrade to unpatched ordering with nothing to show for it
        "function __tierRecord(",
        "catch(t){__tierRecord(t)}",
    )
    for marker in markers:
        if out.count(marker) != 1:
            raise AnchorDrift(f"post-patch self-check failed: {marker!r} not unique")
    if len(out) <= len(src):
        raise AnchorDrift("post-patch self-check failed: output is not larger than input")
    return out


def content_hash_name(path):
    """Zensical names the worker search.<8 hex of content>.min.js. Keep it honest."""
    with open(path, "rb") as handle:
        digest = hashlib.sha256(handle.read()).hexdigest()
    return f"search.{digest[:8]}.min.js"


class DeployError(Exception):
    """The site is not in the state the deploy assumes. Refuse and change nothing
    that would leave it half-migrated."""


def iter_site_files(site_dir):
    """Every file under the site directory. A reference can live in any generated
    format, so nothing is filtered out by extension."""
    for root, _dirs, files in os.walk(site_dir):
        for fname in sorted(files):
            yield os.path.join(root, fname)


def worker_refs(site_dir):
    """(total, {name: count}, files_with_refs) for every search.<hash>.min.js
    mention anywhere in the site. Byte-wise: no encoding assumptions, no file type
    skipped, so the 'zero stale references' claim covers the whole artifact."""
    total, by_name, files_with = 0, {}, set()
    for path in iter_site_files(site_dir):
        with open(path, "rb") as handle:
            blob = handle.read()
        found = WORKER_NAME.findall(blob)
        if not found:
            continue
        files_with.add(path)
        total += len(found)
        for name in found:
            key = name.decode("ascii")
            by_name[key] = by_name.get(key, 0) + 1
    return total, by_name, files_with


def stale_refs(site_dir, expected_name):
    """(count, files, {name: count}) for references to any worker other than
    expected_name, across every file in the site."""
    count, files, by_name = 0, set(), {}
    for path in iter_site_files(site_dir):
        with open(path, "rb") as handle:
            blob = handle.read()
        bad = [name.decode("ascii") for name in WORKER_NAME.findall(blob)
               if name.decode("ascii") != expected_name]
        if bad:
            count += len(bad)
            files.add(path)
            for name in bad:
                by_name[name] = by_name.get(name, 0) + 1
    return count, files, by_name


def unrecognised_refs(site_dir):
    """Files that mention the workers directory but not in the shape this tool
    understands - a new Zensical release would show up here rather than silently
    leaving a stale reference behind."""
    found = []
    for path in iter_site_files(site_dir):
        with open(path, "rb") as handle:
            blob = handle.read()
        if b"workers/search" in blob and not WORKER_NAME.search(blob):
            found.append(path)
    return found


def rewrite_refs(site_dir, new_name):
    """Point every worker reference in the site at new_name, in every file type.
    Returns (references seen, files rewritten)."""
    target = new_name.encode("ascii")
    total, touched = 0, 0
    for path in iter_site_files(site_dir):
        with open(path, "rb") as handle:
            blob = handle.read()
        found = WORKER_NAME.findall(blob)
        if not found:
            continue
        total += len(found)
        if any(name != target for name in found):
            with open(path, "wb") as handle:
                handle.write(WORKER_NAME.sub(target, blob))
            touched += 1
    return total, touched


def run_guard(site_dir, pristine_path, patched_path):
    """Re-run the behavioural guard from inside the deploy, so no `make -i`,
    `make -k` or hand-invoked `deploy-search` can install an unguarded worker.

    The guard is pointed at the search index *inside the site being deployed*: the
    pair being installed is worker + index, and validating them against some other
    index would prove nothing about what is about to ship."""
    if not os.path.exists(GUARD):
        raise DeployError(f"no behavioural guard at {GUARD}")
    index_path = os.path.abspath(os.path.join(site_dir, "search.json"))
    if not os.path.exists(index_path):
        raise DeployError(
            f"no search index at {index_path}: the site being deployed has no index to "
            f"validate the worker against, so the guard cannot run. Nothing was changed."
        )
    try:
        proc = subprocess.run(
            [
                "node", GUARD,
                "--index", index_path,
                "--worker", os.path.abspath(pristine_path),
                "--patched", os.path.abspath(patched_path),
            ],
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise DeployError(f"cannot run the behavioural guard (is node installed?): {exc}")
    if proc.returncode != 0:
        raise DeployError(
            f"the behavioural guard did not pass against {os.path.relpath(index_path, site_dir)} "
            f"of the site being deployed, refusing to install the worker:\n"
            + (proc.stdout + proc.stderr).strip()
        )


def deploy(site_dir, patched_path, pristine_path):
    """Install the patched worker under its real content hash and repoint every
    reference at it, so a browser that cached the old file cannot be served the
    new one under the old name.

    Order matters and is deliberate: prove the worker in the site is the file its
    name claims, prove it is the one the patch was built from, re-run the guard
    against that worker and the index inside this site, install the new bytes,
    rewrite every reference, and only then delete the superseded worker. A failure
    at any point leaves the site serving the worker it was already serving."""
    workers = os.path.join(site_dir, "assets", "javascripts", "workers")
    if not os.path.isdir(workers):
        raise DeployError(f"no workers directory at {workers}")
    present = sorted(n for n in os.listdir(workers) if WORKER_NAME_STR.fullmatch(n))
    if len(present) != 1:
        raise DeployError(f"expected exactly one search.*.min.js in {workers}, found {present}")
    site_name = present[0]
    site_path = os.path.join(workers, site_name)
    # the name Zensical gives the worker is a claim about its bytes; check the claim
    # before trusting it, or a truncated copy / hand-edited build output would be
    # treated as a known worker
    actual_name = content_hash_name(site_path)
    if actual_name != site_name:
        raise DeployError(
            f"{site_name} does not hold the content its name promises: those bytes hash "
            f"to {actual_name}. The build output is truncated or hand-edited. Nothing was "
            f"changed; rebuild the site (`make build`) and try again."
        )
    if not os.path.exists(pristine_path):
        raise DeployError(
            f"no pristine worker at {pristine_path}: run `make patch-search` first - "
            f"the guard needs the unpatched worker to compare against"
        )
    new_name = content_hash_name(patched_path)

    if new_name != site_name:
        # the patched worker must have been built from the worker the site holds now
        built_from = content_hash_name(pristine_path)
        if built_from != site_name:
            raise DeployError(
                f"the patched worker was built from {built_from}, but {site_dir} holds "
                f"{site_name}: the site and the patch come from different builds. "
                f"Run `make build` (or `make patch-search` after `zensical build`) so both "
                f"sides are the same worker."
            )
        # and that worker must be the unpatched bundle this chunk targets
        with open(site_path, encoding="utf-8") as handle:
            audit(handle.read())
        run_guard(site_dir, pristine_path, patched_path)
        new_path = os.path.join(workers, new_name)
        shutil.copyfile(patched_path, new_path)
        with open(new_path, "rb") as deployed, open(patched_path, "rb") as guarded:
            if deployed.read() != guarded.read():
                raise DeployError(f"{new_name} does not match the patched worker it came from")

    if new_name == site_name:
        # The guarded bytes are already what the site serves. There is nothing to
        # install, but the pair that is about to be published - this worker and
        # this site's own index - still has to pass the guard, and the references
        # still have to agree: a site left half-migrated by an interrupted deploy
        # is a build failure, and repairing it here would hide that interruption.
        run_guard(site_dir, pristine_path, site_path)
        total, touched = 0, 0
    else:
        # references move before the old worker is removed, never after
        total, touched = rewrite_refs(site_dir, new_name)
        os.unlink(site_path)

    # post-conditions, on every path including a re-deploy of an already-patched
    # site: every reference in every file type points at the installed worker
    total, by_name, files_with = worker_refs(site_dir)
    stale_count, stale_files, stale_by_name = stale_refs(site_dir, new_name)
    if stale_count:
        raise DeployError(
            f"the site is half-migrated: {stale_count} reference(s) in "
            f"{len(stale_files)} file(s) point at another worker ({stale_by_name}) "
            f"while only {new_name} is installed, so search would 404. Examples: "
            f"{sorted(os.path.relpath(p, site_dir) for p in stale_files)[:3]}. "
            f"Nothing was changed; rebuild the site (`make build`) instead of "
            f"re-running the deploy."
        )
    if not total:
        raise DeployError(
            f"nothing in {site_dir} references {new_name}: the site has no search worker "
            f"to install, so the patch would do nothing"
        )
    missed = unrecognised_refs(site_dir)
    if missed:
        raise DeployError(
            f"{len(missed)} file(s) mention the workers directory in a shape this tool "
            f"does not understand, e.g. {missed[0]}"
        )
    print(
        f"{site_name} -> {new_name}: {total} reference(s) in {len(files_with)} file(s), "
        f"{touched} file(s) rewritten, 0 stale across all file types"
    )
    return new_name, total


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["patch", "deploy", "check"])
    ap.add_argument("path")
    ap.add_argument("second", nargs="?")
    ap.add_argument("--chunk", default=os.path.join(HERE, "tier_patch.js"))
    ap.add_argument(
        "--pristine",
        default=os.path.join(REPO, ".build", "search.worker.pristine.min.js"),
        help="the unpatched worker the patched one was built from; deploy refuses if the "
        "site holds a different file",
    )
    args = ap.parse_args(argv[1:])

    if args.command == "deploy":
        if not args.second:
            raise SystemExit("error: deploy needs the patched worker path")
        try:
            deploy(args.path, args.second, args.pristine)
        except (AnchorDrift, DeployError) as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    src = open(args.path, encoding="utf-8").read()
    if args.command == "check":
        try:
            for name, count, needle in audit(src):
                print(f"ok  {name:16} {count}x  {needle}")
        except AnchorDrift as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0
    if args.command == "patch":
        if not args.second:
            raise SystemExit("error: patch needs an output path")
        chunk = open(args.chunk, encoding="utf-8").read()
        try:
            out = patch(src, chunk)
        except AnchorDrift as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        with open(args.second, "w", encoding="utf-8", newline="") as handle:
            handle.write(out)
        print(f"patched {args.path} -> {args.second} ({len(src)} -> {len(out)} bytes)")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
