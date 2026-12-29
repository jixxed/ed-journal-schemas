#!/usr/bin/env python3
"""
test_enrich_search_index

Regression tests for scripts/enrich_search_index.py. Stdlib only: run it with
`python scripts/test_enrich_search_index.py` (or `uv run scripts/test_enrich_search_index.py`).

The property under test is the one the whole design rests on: injecting the
hidden separators must not change what the visitor sees. The result renderer
parses the title field as HTML and hides the contents of a display:none element,
so the visible title is the title with the separators taken out -- that has to be
character-for-character the title Zensical generated, with no added, lost or
doubled space. The rest of the tests cover the surrounding behaviour: the words
the worker is meant to see, idempotency, the older appended-words design being
replaced by the current design, and the failure handling.
"""

import importlib.util
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "enrich_search_index", os.path.join(HERE, "enrich_search_index.py")
)
enricher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(enricher)

SEPARATOR = enricher.SEPARATOR
failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}{f': {detail}' if detail else ''}")
        failures.append(name)


def visible(title: str) -> str:
    """What the result renderer shows: the text outside display:none elements.

    Mirrors the renderer: it walks the title as HTML, emits the text runs and
    emits the injected span with its style, which hides its content. Only the
    separators this script injects can be present, so removing them is exactly
    what hiding them does.
    """
    return title.replace(SEPARATOR, "")


def indexed_words(title: str) -> list[str]:
    """The terms the worker sees in the title field.

    The worker indexes the text runs of the field (everything outside <...>) and
    splits them on its separator, whose whitespace branch is what the injected
    space hits.
    """
    runs = re.sub(r"<[^>]*>", "", title)
    return [word for word in re.split(r"[\s\-_,:!=\[\]()\\\\\"`/]+", runs) if word]


# ------------------------------------------------------------------ the property
CASES = {
    # title: the terms the separator design leaves in the title field. A boundary
    # is only separated when the word after it is usable, so the text before a
    # stop word or a single letter stays glued to it ("SearchAnd", "JoinA").
    "BuyAmmo": ["Buy", "Ammo"],
    "EngineerCraft": ["Engineer", "Craft"],
    "FCMaterials": ["FC", "Materials"],
    "MarketID": ["Market", "ID"],
    "DockSRV": ["Dock", "SRV"],
    "PVPKill": ["PVP", "Kill"],
    "FSDJump": ["FSD", "Jump"],
    "JoinACrew": ["JoinA", "Crew"],  # single letter is never a word of its own
    "SearchAndRescue": ["SearchAnd", "Rescue"],  # stop word stays glued
    "AppliedToSquadron": ["AppliedTo", "Squadron"],
    "ModuleBuyAndStore": ["Module", "BuyAnd", "Store"],
    "Captain": ["Captain"],  # nothing to separate
    "CaféCraft": ["Café", "Craft"],  # accented lower-case
}

print("visible title unchanged, and the words the worker sees")
for title, expected_words in CASES.items():
    enriched = enricher.inject_separators(title)
    check(
        f"{title}: visible text unchanged",
        visible(enriched) == title,
        f"{enriched!r} shows {visible(enriched)!r}",
    )
    check(
        f"{title}: no stray spaces",
        not re.search(r"^\s|\s$|\s\s", visible(enriched)),
        f"{visible(enriched)!r}",
    )
    check(
        f"{title}: no markup other than separators",
        enriched.replace(SEPARATOR, "") == title
        and enriched.count("<") == enriched.count(SEPARATOR) * SEPARATOR.count("<"),
        f"{enriched!r}",
    )
    check(
        f"{title}: indexed words {expected_words}",
        indexed_words(enriched) == expected_words,
        f"{enriched!r} -> {indexed_words(enriched)}",
    )
    check(
        f"{title}: separator content is whitespace only",
        all(
            content.strip() == ""
            for content in re.findall(r'<span style="display:none">(.*?)</span>', enriched)
        )
        and enriched.count(SEPARATOR) == enriched.count("<span"),
        f"{enriched!r}",
    )

print("\nidempotency and the older design")
for title in CASES:
    once = enricher.inject_separators(title)
    twice = enricher.inject_separators(enricher.strip_injected(once))
    check(f"{title}: applying it twice changes nothing", once == twice, f"{once!r} vs {twice!r}")

legacy = 'BuyAmmo <span style="display:none">Buy Ammo</span>'
check(
    "older appended-words design is replaced by the current one",
    enricher.inject_separators(enricher.strip_injected(legacy))
    == enricher.inject_separators("BuyAmmo"),
    repr(enricher.strip_injected(legacy)),
)
check(
    "a separator title survives strip_injected",
    enricher.strip_injected(enricher.inject_separators("BuyAmmo")) == "BuyAmmo",
)

print("\nenrich() over an index")
items = [
    {"location": "BuyAmmo/", "level": 1, "title": "BuyAmmo"},
    {"location": "Captain/", "level": 1, "title": "Captain"},
    {"location": "BuyAmmo/#properties", "level": 2, "title": "Properties"},
    {"location": "Odd/", "level": 1, "title": "<code>OddName</code>"},
    {"location": "Legacy/", "level": 1, "title": legacy},
]
changed, skipped = enricher.enrich("test", items)
check("markup title is skipped, not split", skipped == 1, f"skipped={skipped}")
check(
    "markup title is left exactly as it was",
    items[3]["title"] == "<code>OddName</code>",
    repr(items[3]["title"]),
)
check(
    "level-2 entries are never touched",
    items[2]["title"] == "Properties",
    repr(items[2]["title"]),
)
check(
    "single-word title is left alone",
    items[1]["title"] == "Captain",
    repr(items[1]["title"]),
)
check("the two enrichable titles were rewritten", changed == 2, f"changed={changed}")
check(
    "every rewritten title still shows its original text",
    all(visible(item["title"]) == visible(enricher.strip_injected(item["title"])) for item in items),
)

second_changed, _ = enricher.enrich("test", items)
check("a second pass changes nothing", second_changed == 0, f"changed={second_changed}")

print("\nthe real index, when a build is present")
index_path = os.path.join(HERE, os.pardir, "site", "search.json")
if os.path.exists(index_path):
    with open(index_path, encoding="utf-8") as handle:
        data = json.load(handle)
    originals = [item.get("title") for item in data["items"]]
    enricher.enrich(index_path, data["items"])
    differences = 0
    for original, item in zip(originals, data["items"]):
        title = item.get("title")
        if not isinstance(title, str) or not isinstance(original, str):
            continue
        # the title Zensical generated, i.e. before any run of this script
        expected = visible(enricher.strip_injected(original))
        if visible(title) != expected:
            differences += 1
            if differences <= 3:
                print(f"       {original!r} shows {visible(title)!r}, not {expected!r}")
    check(f"visible titles unchanged across {len(data['items'])} entries", differences == 0,
          f"{differences} differ")
    check(
        "no separator is injected into a title that already has markup",
        all("<span" not in item["title"] or "<" not in enricher.strip_injected(item["title"])
            for item in data["items"] if isinstance(item.get("title"), str)),
    )
else:
    print(f"  skip  {index_path}: run `make build` first to include the real index")

if failures:
    print(f"\n{len(failures)} check(s) failed")
    raise SystemExit(1)
print("\nall checks passed")
