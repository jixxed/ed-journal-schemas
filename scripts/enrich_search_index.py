#!/usr/bin/env python3
"""
enrich_search_index [PATH ...]

Post-process Zensical's generated search index (site/search.json) so that event
pages are also findable when a visitor types a word from the middle of a joined
CamelCase name (e.g. "craft" finds EngineerCraft), while the joined name itself
keeps matching exactly as before.

For every top-level entry whose title splits into two or more usable words, the
words are appended to the indexed title inside a <span style="display:none">
element. The search worker indexes them (they are text nodes, and the title
field carries the highest search weight), while the result renderer emits them
hidden, so the visible result title is unchanged. Findability by a word part is
a ranking outcome, not a guarantee: the page has to outrank other matches to
appear in the first result page.

Words shorter than MIN_WORD_LENGTH, and the words in STOPWORDS, are skipped:
they would be injected into the highest-weighted field and shuffle the ranking
of unrelated queries.

Idempotent: entries that already carry the marker are left untouched, and when
nothing needs changing the file is not rewritten at all.

Failure handling:
  * a missing file, or one that is not valid JSON, is a build fault -> exit
    non-zero;
  * an index whose structure this script does not understand (for example a
    future Zensical release that nests or renames 'items') is tooling drift ->
    a loud warning is printed and the un-enriched index is left in place, so
    the deploy still succeeds with slightly worse search.
Only 'items' is required; 'config' is never read, and is only checked when it is
present. Nothing is ever written unless the whole index was read and validated,
and the result is written to a temporary file in the same directory and then
moved into place atomically.

A title containing markup is reported and skipped on its own, rather than
splitting it (which would inject markup into the index) or giving up on the
whole index: the count of skipped titles is reported in the summary line.

NOTE: this only affects the generated search index. The rendered pages are not
touched.
"""

import json
import os
import sys
import tempfile

MARKER = '<span style="display:none">'

MIN_WORD_LENGTH = 3
# Short upper-case runs are acronyms (FC, ID, SRV, FSD, PVP), not noise, so they
# get their own, lower length limit. Single letters are still dropped.
MIN_ACRONYM_LENGTH = 2
STOPWORDS = {"and", "to", "on", "in", "of", "a", "the"}


class IndexFileError(Exception):
    """The index file is missing, unreadable or not valid JSON: a build fault."""


class IndexShapeError(Exception):
    """The index parsed, but its structure is not what this script understands."""


class MarkupTitleError(Exception):
    """A title carries markup; splitting it would inject markup into the index."""


def split_camel(title: str) -> list[str]:
    """Split a joined CamelCase title into words.

    Boundaries: lower-case or digit followed by upper-case (EngineerCraft ->
    Engineer, Craft), and the end of an acronym run before a word (FSDJump ->
    FSD, Jump). Uses str.islower()/str.isupper(), so accented lower-case letters
    are handled too: a name like CaféCraft splits into Café and Craft.
    """
    words = []
    start = 0
    for position in range(1, len(title)):
        previous = title[position - 1]
        current = title[position]
        boundary = (previous.islower() or previous.isdigit()) and current.isupper()
        if not boundary and previous.isupper() and current.isupper():
            boundary = position + 1 < len(title) and title[position + 1].islower()
        if boundary:
            words.append(title[start:position])
            start = position
    words.append(title[start:])
    return [word for word in words if word]


def camel_words(title: str) -> list[str]:
    """The usable word parts of a title; [] when there is nothing worth adding."""
    if MARKER in title:
        return []
    if "<" in title or ">" in title:
        raise MarkupTitleError(f"title {title!r} contains markup")
    words = [
        word
        for word in split_camel(title)
        if word.lower() not in STOPWORDS
        and (
            len(word) >= MIN_WORD_LENGTH
            or (word.isupper() and len(word) >= MIN_ACRONYM_LENGTH)
        )
    ]
    return words if len(words) > 1 else []


def read_index(path: str) -> object:
    """Read the index file, raising IndexFileError for a missing or broken file."""
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        raise IndexFileError(
            f"{path}: file not found. Expected Zensical's generated search index here "
            f"(run `make build`, or `zensical build`, first)."
        )
    except OSError as exc:
        raise IndexFileError(f"{path}: cannot read file: {exc}")
    except json.JSONDecodeError as exc:
        raise IndexFileError(f"{path}: not valid JSON: {exc}")


def index_items(path: str, data: object) -> list:
    """Return the entry list, raising IndexShapeError for an unexpected structure.

    Only 'items' is required: this script never reads 'config', so a future
    release that drops it must not switch the feature off. If 'config' is there
    but is not an object, something has moved around and we warn instead.
    """
    if not isinstance(data, dict):
        raise IndexShapeError(
            f"{path}: expected a JSON object with an 'items' key, "
            f"found {type(data).__name__}"
        )
    if "items" not in data:
        raise IndexShapeError(
            f"{path}: expected an 'items' key holding the search index entries; "
            f"found keys: {sorted(data)}"
        )
    if "config" in data and not isinstance(data["config"], dict):
        raise IndexShapeError(
            f"{path}: expected 'config' to be a JSON object, found {type(data['config']).__name__}"
        )
    if not isinstance(data["items"], list):
        raise IndexShapeError(
            f"{path}: expected 'items' to be a list of entries, found {type(data['items']).__name__}"
        )
    for position, item in enumerate(data["items"]):
        if not isinstance(item, dict):
            raise IndexShapeError(
                f"{path}: expected items[{position}] to be a JSON object, "
                f"found {type(item).__name__}"
            )
    return data["items"]


def enrich(path: str, items: list) -> tuple[int, int]:
    """Append the word parts to every top-level title, in place.

    Returns (enriched count, skipped count). A title this script cannot split is
    reported and skipped on its own: one unexpected title costs one page, not the
    whole feature.
    """
    changed = 0
    skipped = 0
    for item in items:
        if item.get("level") != 1:
            continue
        title = item.get("title")
        if not isinstance(title, str):
            continue
        try:
            words = camel_words(title)
        except MarkupTitleError as exc:
            skipped += 1
            print(
                f"warning: {path}: {exc} -- this entry is left as it is, so its page "
                f"will not match the word parts of its own name.",
                file=sys.stderr,
            )
            continue
        if not words:
            continue
        item["title"] = f'{title} {MARKER}{" ".join(words)}</span>'
        changed += 1
    return changed, skipped


def write_index(path: str, data: object) -> None:
    """Write via a temporary file in the same directory, then replace atomically."""
    directory = os.path.dirname(path) or "."
    handle, temporary = tempfile.mkstemp(dir=directory, prefix=".search-index-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, separators=(",", ":"))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def main(argv: list[str]) -> int:
    paths = argv[1:] or ["site/search.json"]
    for path in paths:
        try:
            data = read_index(path)
        except IndexFileError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1

        try:
            items = index_items(path, data)
            changed, skipped = enrich(path, items)
        except (IndexShapeError, MarkupTitleError) as exc:
            print(
                f"warning: {exc} -- this search index is not understood by "
                f"scripts/enrich_search_index.py, so it is left as it is: search will "
                f"still work, but will not match the word parts of joined event names "
                f"(e.g. 'craft' will not find EngineerCraft).",
                file=sys.stderr,
            )
            continue

        try:
            if changed:
                write_index(path, data)
        except OSError as exc:
            print(f"error: {path}: cannot write file: {exc}", file=sys.stderr)
            return 1

        note = f" (skipped {skipped} titles this script cannot split)" if skipped else ""
        if changed:
            print(f"enriched {changed} search index entries in {path}{note}")
        else:
            print(
                f"{path}: nothing to do (already enriched, or no joined titles)"
                f"{note}; file left untouched"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
