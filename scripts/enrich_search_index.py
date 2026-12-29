#!/usr/bin/env python3
"""
enrich_search_index [PATH ...]

Post-process Zensical's generated search index (site/search.json) so that event
pages are also findable when a visitor types a word from the middle of a joined
CamelCase name (e.g. "craft" finds EngineerCraft), while the joined name itself
keeps matching exactly as before.

For every top-level entry whose title splits into two or more usable words, a
hidden space is inserted at the CamelCase boundaries inside the title:
"BuyAmmo" becomes "Buy<span style="display:none"> </span>Ammo". The search worker
indexes the text runs of a title field, so the words become real terms of the
title ("Buy" and "Ammo"), while the renderer emits the separator inside a
display:none element: the visible result title is exactly the original title,
character for character, and the engine's own highlight lands on the visible
characters of the name.

A boundary is only separated when the word that follows it is usable. The word
before a separator keeps its joined form as a term ("SearchAnd" for
SearchAndRescue), which the worker's prefix expansion still matches, so the
joined name and its prefix keep matching while stop words ("And", "To", "A")
never become terms of the title.

Words shorter than MIN_WORD_LENGTH, and the words in STOPWORDS, are never made
into terms: they would be injected into the highest-weighted field and shuffle
the ranking of unrelated queries.

Findability by a word part is a ranking outcome, not a guarantee: the page has
to outrank other matches to appear in the first result page.

Idempotent: any markup this script injected in an earlier run (including the
older design that appended the words at the end) is removed first and then
re-applied, so running it twice is a no-op, and when nothing needs changing the
file is not rewritten at all.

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

# A CamelCase boundary marker: a space the search worker indexes as a word
# separator and the result renderer hides, so the visible title is unchanged.
SEPARATOR = '<span style="display:none"> </span>'
# The design this script replaced (words appended after the title). Titles still
# carrying it are rewritten in the current design instead of being skipped.
LEGACY_MARKER = '<span style="display:none">'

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


def camel_boundaries(title: str) -> list[int]:
    """The offsets in `title` where one CamelCase word ends and the next begins.

    Boundaries: lower-case or digit followed by upper-case (EngineerCraft ->
    Engineer, Craft), and the end of an acronym run before a word (FSDJump ->
    FSD, Jump). Uses str.islower()/str.isupper(), so accented lower-case letters
    are handled too: a name like CaféCraft splits into Café and Craft.
    """
    boundaries = []
    for position in range(1, len(title)):
        previous = title[position - 1]
        current = title[position]
        boundary = (previous.islower() or previous.isdigit()) and current.isupper()
        if not boundary and previous.isupper() and current.isupper():
            boundary = position + 1 < len(title) and title[position + 1].islower()
        if boundary:
            boundaries.append(position)
    return boundaries


def split_camel(title: str) -> list[str]:
    """Split a joined CamelCase title into words."""
    cuts = [0, *camel_boundaries(title), len(title)]
    return [title[start:end] for start, end in zip(cuts, cuts[1:]) if end > start]


def usable(word: str) -> bool:
    """Whether a word is worth making into a term of the highest-weighted field."""
    return word.lower() not in STOPWORDS and (
        len(word) >= MIN_WORD_LENGTH
        or (word.isupper() and len(word) >= MIN_ACRONYM_LENGTH)
    )


def camel_words(title: str) -> list[str]:
    """The usable word parts of a title; [] when there is nothing worth adding."""
    if "<" in title or ">" in title:
        raise MarkupTitleError(f"title {title!r} contains markup")
    words = [word for word in split_camel(title) if usable(word)]
    return words if len(words) > 1 else []


def strip_injected(title: str) -> str:
    """Remove markup this script injected in an earlier run, either design.

    SEPARATOR starts with LEGACY_MARKER, so the separators go first.
    """
    title = title.replace(SEPARATOR, "")
    position = title.find(LEGACY_MARKER)
    if position != -1:
        title = title[:position].rstrip()
    return title


def inject_separators(title: str) -> str:
    """Insert a hidden space at every boundary followed by a usable word.

    The word before a boundary keeps its joined form, so "SearchAndRescue" gains
    the term "Rescue" without "And" becoming a term of the title, and the prefix
    "SearchAnd" is still reachable by prefix expansion.
    """
    boundaries = camel_boundaries(title)
    if not boundaries:
        return title
    words = split_camel(title)
    result = ""
    last = 0
    for index, position in enumerate(boundaries):
        if usable(words[index + 1]):
            result += title[last:position] + SEPARATOR
            last = position
    return result + title[last:]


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
    """Separate the CamelCase words of every top-level title, in place.

    Returns (enriched count, skipped count). A title this script cannot split is
    reported and skipped on its own: one unexpected title costs one page, not the
    whole feature. Any markup injected by an earlier run is removed first, so a
    title is rewritten only when the current design would give it something new.
    """
    changed = 0
    skipped = 0
    for item in items:
        if item.get("level") != 1:
            continue
        title = item.get("title")
        if not isinstance(title, str):
            continue
        plain = strip_injected(title)
        try:
            words = camel_words(plain)
        except MarkupTitleError as exc:
            skipped += 1
            print(
                f"warning: {path}: {exc} -- this entry is left as it is, so its page "
                f"will not match the word parts of its own name.",
                file=sys.stderr,
            )
            continue
        enriched = inject_separators(plain) if words else plain
        if enriched != title:
            item["title"] = enriched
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
