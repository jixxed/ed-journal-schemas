#!/usr/bin/env python3
"""Prove the search-worker guards still fail when they should.

The patcher's anchor audit, the behavioural guard and the performance check are
only worth having if they fail on a bundle that moved or a patch that misbehaves.
Each case below feeds a deliberately broken variant (scripts/tests/fixtures/,
regenerate with scripts/tests/make_drift_fixtures.py) to the check that is
supposed to catch it, and fails this test if that check lets it through. A
positive control at the start checks the real patched worker still passes, so a
check that fails everything cannot pass this test either.

Stdlib only: `uv run scripts/tests/test_search_patch_guards.py`.
Needs `make build` (or `make patch-search`) to have run first.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
FIXTURES = os.path.join(HERE, "fixtures")
PATCHER = os.path.join(REPO, "scripts", "search", "patch_worker.py")
GUARD = os.path.join(REPO, "scripts", "search", "guard_search_order.mjs")
SWEEP = os.path.join(REPO, "scripts", "search", "safety_sweep.mjs")
PERF = os.path.join(REPO, "scripts", "search", "perf_check.mjs")
PRISTINE = os.path.join(REPO, ".build", "search.worker.pristine.min.js")
PATCHED = os.path.join(REPO, ".build", "search.worker.patched.min.js")
REPO_INDEX = os.path.join(REPO, "site", "search.json")

failures = []


def check(name, ok, detail=""):
    print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    if not ok:
        print(f"       {detail}")
        failures.append(name)


def run(argv, cwd=REPO):
    proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True)
    return proc.returncode, proc.stdout + proc.stderr


def guard_against(fixture):
    """Run the behavioural guard with the fixture as the patched worker."""
    return run(
        ["node", GUARD, "--worker", PRISTINE, "--patched", os.path.join(FIXTURES, fixture)]
    )


def hash_name(path):
    """The name Zensical would give this file: search.<sha256[:8]>.min.js."""
    digest = hashlib.sha256(open(path, "rb").read()).hexdigest()
    return f"search.{digest[:8]}.min.js"


def make_site(tmp, worker_src, refs, index_src=None):
    """A minimal built site: one worker file, a search index, and generated files
    that reference the worker. `refs` maps a file name under the site dir to the
    worker name it points at. Deliberately uses several file types, because a
    reference can live in any of them. `index_src` is the index the site ships
    with; the deploy has to guard the worker against that one."""
    site = os.path.join(tmp, "site")
    workers = os.path.join(site, "assets", "javascripts", "workers")
    os.makedirs(workers)
    # Zensical names the worker after its content, so the copy has to be named that way
    installed = hash_name(worker_src)
    shutil.copyfile(worker_src, os.path.join(workers, installed))
    if index_src is not None:
        shutil.copyfile(index_src, os.path.join(site, "search.json"))
    for fname, ref_name in refs.items():
        path = os.path.join(site, fname)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(
                f'{{"config":{{"lang":null}},'
                f'"search":"./assets/javascripts/workers/{ref_name}"}}'
            )
    return site


def tiny_index(path, count=4):
    """An index too small for the guard to judge anything with."""
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(
            {"config": {"lang": None, "separator": "[\\s\\-]+"},
             "items": [{"location": f"E{i}/", "text": "", "title": f"E{i}", "level": 1}
                       for i in range(count)]},
            handle,
        )
    return path


def read_all(site):
    """Every file under the site dir, as text, for 'what does the site now say'."""
    blobs = {}
    for root, _dirs, files in os.walk(site):
        for fname in files:
            path = os.path.join(root, fname)
            blobs[os.path.relpath(path, site)] = open(path, "rb").read().decode("utf-8", "replace")
    return blobs


def deploy_cases():
    """The three deploy holes the integration review demonstrated by execution."""
    patched_name = hash_name(PATCHED)
    pristine_name = hash_name(PRISTINE)

    with tempfile.TemporaryDirectory() as tmp:
        # 1. half-migrated: the patched worker is installed, but index.html still
        #    points at a worker that no longer exists
        site = make_site(tmp, PATCHED, {"index.html": "search.deadbeef.min.js"},
                         index_src=REPO_INDEX)
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy refuses a half-migrated site", code != 0, f"exit {code}: {out.strip()[:300]}")
        check("refusal names the dangling worker", "deadbeef" in out, out.strip()[:300])
        check("refusal says the site is half-migrated", "half-migrated" in out, out.strip()[:300])
        blobs = read_all(site)
        check(
            "refusal changes nothing: the dangling reference is left for a human to see",
            "deadbeef" in blobs.get("index.html", ""),
            blobs.get("index.html", "")[:200],
        )
        check(
            "refusal deletes nothing",
            os.path.exists(os.path.join(site, "assets", "javascripts", "workers", patched_name)),
            "the installed worker was removed on the failure path",
        )

    with tempfile.TemporaryDirectory() as tmp:
        # 2. the same, but the stale reference lives in a non-HTML file: the scan
        #    has to cover every file type, not just pages
        site = make_site(tmp, PATCHED, {"manifest.webmanifest": "search.cafe1234.min.js"},
                         index_src=REPO_INDEX)
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy scans non-HTML files too", code != 0, f"exit {code}: {out.strip()[:300]}")
        check("and names the stale reference it found there", "cafe1234" in out, out.strip()[:300])

    with tempfile.TemporaryDirectory() as tmp:
        # 3. the patched worker was built from a different bundle than the site holds
        other = os.path.join(FIXTURES, "worker.drifted.min.js")
        other_name = hash_name(other)
        site = make_site(tmp, other, {"index.html": other_name})
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy refuses when the site holds another build's worker", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("refusal says which two builds disagree",
              other_name in out and pristine_name in out, out.strip()[:300])
        check("refusal leaves the other build's worker in place",
              os.path.exists(os.path.join(site, "assets", "javascripts", "workers", other_name)),
              "the site's worker was removed even though the deploy refused")

    with tempfile.TemporaryDirectory() as tmp:
        # 4. positive control: a real migration, with references in four file types
        site = make_site(tmp, PRISTINE, {
            "index.html": pristine_name,
            "BuyAmmo/index.html": pristine_name,
            "sitemap.xml": pristine_name,
            "manifest.webmanifest": pristine_name,
        }, index_src=REPO_INDEX)
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy migrates a consistent site", code == 0, f"exit {code}: {out.strip()[:300]}")
        blobs = read_all(site)
        ref_files = {name: blob for name, blob in blobs.items() if "workers/search." in blob}
        check("every file type was rewritten", len(ref_files) == 4, str(sorted(ref_files)))
        check("no reference to the unpatched worker survives",
              all(pristine_name not in blob for blob in blobs.values()),
              "a page still points at the unpatched worker")
        check("every reference points at the installed worker",
              all(patched_name in blob for blob in ref_files.values()),
              "a reference did not move")
        check("the superseded worker is gone",
              not os.path.exists(os.path.join(site, "assets", "javascripts", "workers", pristine_name)),
              "the unpatched worker is still being served")

    with tempfile.TemporaryDirectory() as tmp:
        # 5. the worker's name lies about its bytes: a truncated copy, or build
        #    output someone edited by hand. The name is a claim, not a fact.
        site = make_site(tmp, PRISTINE, {"index.html": pristine_name}, index_src=REPO_INDEX)
        installed = os.path.join(site, "assets", "javascripts", "workers", pristine_name)
        with open(installed, "r+b") as handle:
            handle.truncate(os.path.getsize(installed) // 2)
        lying_hash = hash_name(installed)
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy refuses a worker whose name lies about its bytes", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("the refusal names both the claimed and the real hash",
              pristine_name in out and lying_hash[:7] in out, out.strip()[:300])
        check("and says the build output is damaged", "truncated or hand-edited" in out,
              out.strip()[:300])
        check("nothing was installed",
              not os.path.exists(os.path.join(site, "assets", "javascripts", "workers", patched_name)),
              "a worker was installed over a damaged build")
        check("nothing was rewritten",
              pristine_name in read_all(site).get("index.html", ""),
              "page references moved even though the deploy refused")

    with tempfile.TemporaryDirectory() as tmp:
        # 6. the guard must judge the worker against the index inside the site being
        #    deployed, not against whatever index happens to be in the repository
        site = make_site(tmp, PRISTINE, {"index.html": pristine_name},
                        index_src=tiny_index(os.path.join(tmp, "tiny.json")))
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy refuses when the site's own index cannot be judged", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("the refusal comes from the site's index, not the repo's",
              "too few to judge" in out and "search.json" in out, out.strip()[:400])
        check("the site keeps its unpatched worker",
              os.path.exists(os.path.join(site, "assets", "javascripts", "workers", pristine_name)),
              "the worker was replaced even though the guard could not validate it")

    with tempfile.TemporaryDirectory() as tmp:
        # 6b. a site that already serves the patched worker is guarded too, against
        #     its own index: re-running the deploy must not wave it through
        site = make_site(tmp, PATCHED, {"index.html": patched_name},
                        index_src=tiny_index(os.path.join(tmp, "tiny2.json")))
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("a site already serving the patched worker is still guarded", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("and that guard used the site's own index", "too few to judge" in out,
              out.strip()[:400])

    with tempfile.TemporaryDirectory() as tmp:
        # 6c. and a site with no index at all cannot be validated
        site = make_site(tmp, PRISTINE, {"index.html": pristine_name})
        code, out = run([sys.executable, PATCHER, "deploy", site, PATCHED, "--pristine", PRISTINE])
        check("deploy refuses a site with no search index to guard against", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("and says so by name", "no search index" in out, out.strip()[:300])


CHUNK = os.path.join(REPO, "scripts", "search", "tier_patch.js")
# the same edit make_drift_fixtures.py uses to build worker.slow.min.js: a busy
# wait on long queries only, so the perf gate has something to catch
SLOW_SWAP = (
    "function __tierApply(t,r,e){var l=t.query",
    "function __tierApply(t,r,e){if(__tierInput&&__tierInput.length>100)"
    "{var __t0=Date.now();while(Date.now()-__t0<40);}var l=t.query",
)


def stamp_cases():
    """The stale-artifact hole the review demonstrated: a patch step that fails
    leaves the PREVIOUS build's patched worker in .build, and deploy installs it
    because the only provenance check compares a hash the failed step refreshed."""
    pristine_name = hash_name(PRISTINE)

    with tempfile.TemporaryDirectory() as tmp:
        # 1. the patched worker came from a different chunk than the one in the repo
        slow_chunk = os.path.join(tmp, "slow_chunk.js")
        chunk_src = open(CHUNK, encoding="utf-8").read()
        if chunk_src.count(SLOW_SWAP[0]) != 1:
            check("slow-chunk case: the chunk still has the tier-apply needle", False, "")
            return
        with open(slow_chunk, "w", encoding="utf-8", newline="") as handle:
            handle.write(chunk_src.replace(*SLOW_SWAP))
        slow_worker = os.path.join(tmp, "slow.min.js")
        code, out = run([sys.executable, PATCHER, "patch", PRISTINE, slow_worker,
                         "--chunk", slow_chunk])
        check("a patched worker can be built from an alternative chunk", code == 0,
              f"exit {code}: {out.strip()[:300]}")
        site = make_site(tmp, PRISTINE, {"index.html": pristine_name}, index_src=REPO_INDEX)
        code, out = run([sys.executable, PATCHER, "deploy", site, slow_worker,
                         "--pristine", PRISTINE, "--chunk", CHUNK])
        check("deploy refuses a patched worker built from a different chunk", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("the refusal names both chunk stamps", "was built from chunk" in out, out.strip()[:400])
        check("and installs nothing",
              not os.path.exists(os.path.join(site, "assets", "javascripts", "workers",
                                              hash_name(slow_worker))),
              "a worker from another chunk was installed")

        # 2. the same worker, but now the chunk it came from is the one supplied: the
        #    stamp passes and the performance gate is what stops it
        code, out = run([sys.executable, PATCHER, "deploy", site, slow_worker,
                         "--pristine", PRISTINE, "--chunk", slow_chunk])
        check("deploy runs the performance gate, not only the behavioural guard",
              code != 0, f"exit {code}: {out.strip()[:300]}")
        check("the refusal comes from the performance gate",
              "performance gate" in out, out.strip()[:500])
        check("and the gate names the slow query it tripped on", "200-token query" in out,
              out.strip()[:500])
        check("nothing was installed on the perf failure",
              not os.path.exists(os.path.join(site, "assets", "javascripts", "workers",
                                              hash_name(slow_worker))),
              "a worker the performance gate rejected was installed")
        check("the site still serves its own worker",
              os.path.exists(os.path.join(site, "assets", "javascripts", "workers", pristine_name)),
              "the site's worker was removed even though the deploy refused")

    with tempfile.TemporaryDirectory() as tmp:
        # 3. a patched worker from before the stamp existed: provenance unknown
        unmarked = os.path.join(tmp, "unmarked.min.js")
        body = open(PATCHED, encoding="utf-8").read()
        stripped = re.sub(r"/\*__chunk_sha256__:[0-9a-f]{12}\*/", "", body, count=1)
        if stripped == body:
            check("stamp case: the patched worker carries a chunk stamp", False, body[:200])
            return
        with open(unmarked, "w", encoding="utf-8", newline="") as handle:
            handle.write(stripped)
        site = make_site(tmp, PRISTINE, {"index.html": pristine_name}, index_src=REPO_INDEX)
        code, out = run([sys.executable, PATCHER, "deploy", site, unmarked,
                         "--pristine", PRISTINE])
        check("deploy refuses a patched worker with no chunk stamp", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("and says it is a leftover from an older build", "no chunk stamp" in out,
              out.strip()[:400])
        check("nothing was installed",
              not os.path.exists(os.path.join(site, "assets", "javascripts", "workers",
                                              hash_name(unmarked))),
              "an unprovenanced worker was installed")

    with tempfile.TemporaryDirectory() as tmp:
        # 4. the patch step itself must not leave a previous output behind when it
        #    fails: that file is what a later deploy would install
        stale = os.path.join(tmp, "out.min.js")
        with open(stale, "w", encoding="utf-8", newline="") as handle:
            handle.write("left over from the previous build")
        code, out = run([sys.executable, PATCHER, "patch",
                         os.path.join(FIXTURES, "worker.drifted.min.js"), stale])
        check("a failed patch exits non-zero", code != 0, f"exit {code}")
        check("a failed patch removes the previous build's output",
              not os.path.exists(stale),
              "the stale patched worker is still there for deploy to install")
        # and the deploy that then runs must refuse by name, not crash
        site = make_site(tmp, PRISTINE, {"index.html": pristine_name}, index_src=REPO_INDEX)
        code, out = run([sys.executable, PATCHER, "deploy", site, stale,
                         "--pristine", PRISTINE])
        check("deploy refuses when there is no patched worker to install", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("and says the patch step did not produce one",
              "the patch step did not produce one" in out and "Traceback" not in out,
              out.strip()[:400])


def main():
    for required in (PRISTINE, PATCHED, REPO_INDEX):
        if not os.path.exists(required):
            print(
                f"error: {os.path.relpath(required, REPO)} is missing -- run `make build` "
                f"(or `make patch-search`) first.",
                file=sys.stderr,
            )
            return 1

    print("positive control: the real patched worker passes the behavioural guard")
    code, out = run(["node", GUARD])
    check("patched worker passes the guard", code == 0, out.strip()[:400])

    print("\nworker.drifted.min.js: a moved anchor must stop the patcher by name")
    drifted = os.path.join(FIXTURES, "worker.drifted.min.js")
    code, out = run([sys.executable, PATCHER, "check", drifted])
    check("anchor audit exits non-zero", code != 0, f"exit {code}: {out.strip()[:400]}")
    check("anchor audit names the capture-plugin anchor", "capture-plugin" in out, out.strip()[:400])
    check(
        "anchor audit says how many times it occurred",
        "occurred 0 time(s)" in out,
        out.strip()[:400],
    )
    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, "out.min.js")
        code, out = run([sys.executable, PATCHER, "patch", drifted, out_path])
        check("patch exits non-zero on the drifted worker", code != 0, f"exit {code}")
        check(
            "patch names the drifted anchor in its error",
            "capture-plugin" in out,
            out.strip()[:400],
        )
        check(
            "patch leaves no output file behind",
            not os.path.exists(out_path),
            "an output file was written for a failed patch",
        )

    print("\nthe two anchors the infix stage added must fail the audit by name")
    for fixture, anchor, others in (
        ("worker.drifted-infix.min.js", "infix-plugin", None),
        ("worker.drifted-hl.min.js", "hl-narrow", "1 of 5 anchors"),
    ):
        path = os.path.join(FIXTURES, fixture)
        code, out = run([sys.executable, PATCHER, "check", path])
        check(f"anchor audit exits non-zero on {fixture}", code != 0, f"exit {code}: {out.strip()[:300]}")
        check(f"anchor audit names the {anchor} anchor", anchor in out, out.strip()[:400])
        if others:
            check(f"{fixture} drifts that anchor alone", others in out, out.strip()[:300])
        with tempfile.TemporaryDirectory() as tmp:
            out_path = os.path.join(tmp, "out.min.js")
            code, out = run([sys.executable, PATCHER, "patch", path, out_path])
            check(f"patch exits non-zero on {fixture}", code != 0, f"exit {code}")
            check(f"patch names {anchor} on {fixture}", anchor in out, out.strip()[:300])
            check(f"patch leaves no output file for the {anchor} drift",
                  not os.path.exists(out_path), "an output file was written for a failed patch")

    print("\nworker.no-infix.min.js: an infix stage that never runs must be caught")
    code, out = guard_against("worker.no-infix.min.js")
    check("guard exits non-zero when the infix stage adds nothing", code != 0, f"exit {code}")
    check("guard says the infix stage is not adding matches",
          "infix stage is not adding matches" in out, out.strip()[:400])
    check("guard also says the page containing the typed fragment never appears",
          "do not put the page that contains them on page 1" in out, out.strip()[:400])

    print("\nworker.no-hlnarrow.min.js: an interior match marked as a whole word must be caught")
    code, out = guard_against("worker.no-hlnarrow.min.js")
    check("guard exits non-zero when marks are not narrowed", code != 0, f"exit {code}")
    check("guard reports marks that miss the typed characters",
          "no mark covering exactly the typed characters" in out, out.strip()[:400])
    # the guard's report is JSON, so the quotes inside the message are escaped
    check("and names the flagship raft case",
          r'mark for \"raft\" on EngineerCraft/ is' in out, out.strip()[:400])
    # the defect this fixture reproduces at large: a multi-word query whose mark
    # length is taken from the wrong word ("supercruise exit" marking "Supe"). The
    # 17 full-title queries are pinned by name so the class cannot come back.
    check("guard names the full-title mark fixtures it lost",
          "full-title mark fixtures pass" in out and "supercruise exit" in out,
          out.strip()[:600])
    check("guard reports the truncated marks as lost query-word coverage",
          "are no longer marked" in out, out.strip()[:600])

    print("\nworker.widehl.min.js: a mark that widens must be caught by name")
    code, out = guard_against("worker.widehl.min.js")
    check("guard exits non-zero when a mark widens", code != 0, f"exit {code}")
    check("guard says a mark is wider than anything the shipped worker marked",
          "wider than anything the shipped worker marked" in out, out.strip()[:500])
    check("and names the row it widened on", "ModuleBuyAndStore/" in out, out.strip()[:500])

    print("\nworker.losthits.min.js: a patch that drops hits must be caught")
    code, out = guard_against("worker.losthits.min.js")
    check("guard exits non-zero when hits are lost", code != 0, f"exit {code}")
    check("guard reports the lost hits by name",
          "found by the shipped worker and are missing after the patch" in out, out.strip()[:400])

    print("\nworker.silent.min.js: a patch that throws internally must not pass quietly")
    code, out = guard_against("worker.silent.min.js")
    check("guard exits non-zero on the silently failing patch", code != 0, f"exit {code}")
    check(
        "guard reports the swallowed error",
        "swallowed" in out and "PtRenamed is not defined" in out,
        out.strip()[:400],
    )

    print("\nworker.wrongslot.min.js: sorting after pagination must be caught")
    code, out = guard_against("worker.wrongslot.min.js")
    check("guard exits non-zero on the wrong-slot patch", code != 0, f"exit {code}")
    # the old proof - "a sort after the cut can never change which hits are on
    # page 1" - no longer separates the two, because the infix stage changes page
    # membership on its own. The tier sequence across the page boundary does.
    check(
        "guard says the tier order breaks across the page boundary",
        "tier order breaks across the page boundary" in out,
        out.strip()[:400],
    )

    print("\nthe guard must not hang, and must not judge a build that never generated pages")
    with tempfile.TemporaryDirectory() as tmp:
        hanging = os.path.join(tmp, "worker.hang.min.js")
        with open(hanging, "w", encoding="utf-8") as handle:
            handle.write("self.onmessage = function () { /* accepts, never answers */ };\n")
        code, out = run(
            ["node", GUARD, "--worker", hanging, "--patched", PATCHED, "--timeout", "1500"]
        )
        check("a worker that never replies fails the guard instead of hanging the build",
              code != 0, f"exit {code}")
        check("the timeout reason is named", "never replied" in out, out.strip()[:300])

        tiny = os.path.join(tmp, "search.json")
        with open(tiny, "w", encoding="utf-8") as handle:
            json.dump({"config": {"lang": None, "separator": "[\\s\\-]+"},
                       "items": [{"location": f"E{i}/", "text": "", "title": f"E{i}", "level": 1}
                                 for i in range(4)]}, handle)
        code, out = run(["node", GUARD, "--index", tiny])
        check("a 4-document index is refused, not judged", code != 0, f"exit {code}")
        check("the refusal says to run make generate", "make generate" in out, out.strip()[:300])

        # the safety sweep must time out too: neuter the real bundle's reply switch
        src = open(PRISTINE, encoding="utf-8").read()
        neutered = src.replace("switch(t.type){case 0:", "switch(-1){case 0:", 1)
        if neutered == src:
            check("sweep timeout case: reply switch anchor found in the bundle", False,
                  "switch(t.type){case 0: is gone from the worker - re-derive this case")
        else:
            hung = os.path.join(tmp, "worker.hung.min.js")
            with open(hung, "w", encoding="utf-8", newline="") as handle:
                handle.write(neutered)
            code, out = run(["node", SWEEP, "--worker", hung, "--patched", PATCHED,
                             "--timeout", "1500"])
            check("the safety sweep times out instead of hanging", code != 0, f"exit {code}")
            check("and names the timeout", "never replied" in out, out.strip()[:300])

            code, out = run(["node", PERF, "--worker", hung, "--patched", PATCHED,
                             "--timeout", "1500"])
            check("the performance check times out instead of hanging", code != 0, f"exit {code}")
            check("and names the timeout", "never replied" in out, out.strip()[:300])

    print("\nperf check: it must pass the real patch and fail a patch that got slow")
    code, out = run(["node", PERF])
    check("the real patched worker passes the performance check", code == 0, out.strip()[:400])
    code, out = run(["node", PERF, "--patched", os.path.join(FIXTURES, "worker.slow.min.js")])
    check("a patch that slows a long query fails the performance check", code != 0,
          f"exit {code}: {out.strip()[:300]}")
    check("and names the 200-token query it tripped on", "200-token query" in out,
          out.strip()[:400])
    # the cap proof reads the worker's own counters, so a patch whose infix stage
    # never runs fails it as well - the cap cannot be proven from the source alone
    code, out = run(["node", PERF, "--patched", os.path.join(FIXTURES, "worker.no-infix.min.js")])
    check("a patch whose infix stage never runs fails the cap proof", code != 0,
          f"exit {code}: {out.strip()[:300]}")
    check("and says the work cap is not being enforced",
          "work cap is not being enforced" in out, out.strip()[:400])
    # the gate normalises the allowance by the extra documents the patch scores, so
    # it must still catch a slowdown on queries that gain nothing. worker.slow40x
    # is a flat 40 ms on every short query: no extra hits, so no extra allowance.
    code, out = run(["node", PERF, "--patched", os.path.join(FIXTURES, "worker.slow40x.min.js")])
    check("a flat 40x slowdown on short queries fails the performance check", code != 0,
          f"exit {code}: {out.strip()[:300]}")
    check("and the refusal is the per-query gate, naming a real-corpus query",
          "is allowed" in out and "real queries" in out, out.strip()[:500])
    # the corpora must be real: without a floor, a build that never ran
    # `make generate` gets a vacuous perf pass over a handful of documents
    with tempfile.TemporaryDirectory() as tmp:
        tiny = tiny_index(os.path.join(tmp, "search.json"))
        code, out = run(["node", PERF, "--index", tiny])
        check("the performance check refuses an index too small to time", code != 0,
              f"exit {code}: {out.strip()[:300]}")
        check("and says to run make generate", "make generate" in out, out.strip()[:300])

    print("\ndeploy: it must refuse a site it does not understand, and migrate one it does")
    deploy_cases()

    print("\nprovenance: a patched worker must name the chunk it came from")
    stamp_cases()

    if failures:
        print(f"\n{len(failures)} check(s) failed")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
