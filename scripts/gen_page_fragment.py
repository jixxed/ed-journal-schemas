#!/usr/bin/env python3
"""
gen_page_fragment --output-dir DIR schema ...

Writes one Markdown fragment per event schema.

NOTE: This script was implemented with the help of generative AI, using Opencode with Big Pickle. 0rwx:WRITE
"""

import argparse
import html
import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = REPO_DIR / "schemas"
EVENT_SCHEMA = SCHEMAS_DIR / "_Event.json"
GENERATED_MARKER = "<!-- GENERATED FILE. DO NOT MODIFY BY HAND -->\n\n"
RAW_SCHEMA_BASE = (
    "https://raw.githubusercontent.com/jixxed/ed-journal-schemas/main/schemas"
)
HISTORY_BASE = "https://github.com/jixxed/ed-journal-schemas/commits/main/schemas"
COMMIT_BASE = "https://github.com/jixxed/ed-journal-schemas/commit"
RECENT_COMMITS_LIMIT = 5


def anchor(text: str) -> str:
    """Return the anchor generated for a Markdown heading."""
    text = re.sub(r"[^\w\s-]", "", text.lower())
    return re.sub(r"[-\s]+", "-", text).strip("-")


@dataclass
class Row:
    """One row in a property table."""

    name: str
    type: str
    required: bool
    description: str
    examples: list[Any]
    link: str | None = None
    description_codeblock: bool = False


@dataclass
class Table:
    """A property table and any tables for arrays of objects below it."""

    title: str
    rows: list[Row] = field(default_factory=list)
    children: list["Table"] = field(default_factory=list)


def resolve(
    schema: dict[str, Any],
    document: dict[str, Any],
    base_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Follow a schema's $ref, returning the target and its context."""
    ref = schema.get("$ref")

    if ref is None:
        return schema, document, base_dir

    file_name, _, pointer = ref.partition("#")

    if file_name:
        path = base_dir / file_name
        document = json.loads(path.read_text(encoding="utf-8"))
        base_dir = path.parent

    target: Any = document

    if pointer:
        for token in pointer.lstrip("/").split("/"):
            target = target[token]

    return target, document, base_dir


def ref_name(schema: dict[str, Any]) -> str | None:
    """Return the definition name targeted by a schema's $ref, if any."""
    ref = schema.get("$ref")

    if ref is None:
        return None

    file_name, _, pointer = ref.partition("#")

    if pointer:
        return pointer.rstrip("/").rsplit("/", 1)[-1]

    return Path(file_name).stem if file_name else None


def is_object(schema: dict[str, Any]) -> bool:
    return schema.get("type") == "object"


def scalar_type(schema: dict[str, Any]) -> str:
    schema_type = schema.get("type")

    if schema_type:
        return schema_type

    branches = schema.get("anyOf")

    if branches:
        types = [branch.get("type", "unknown") for branch in branches]
        return " | ".join(dict.fromkeys(types))

    return "unknown"


def array_type(item: dict[str, Any]) -> str:
    if is_object(item):
        return "array"

    return f"array<{scalar_type(item)}>"


def format_description(description: str, codeblock: bool = False) -> str:
    escaped = html.escape(description).replace("\n", "<br>").replace("|", "&#124;")

    if codeblock:
        return f"<pre>{escaped}</pre>"

    return escaped


def format_example(value: Any) -> str:
    if isinstance(value, str):
        return value or ""

    if isinstance(value, float) and value.is_integer():
        return str(int(value))

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def collect_rows(
    document: dict[str, Any],
    base_dir: Path,
    properties: dict[str, Any],
    required: list[str],
    row_prefix: str,
    table_path: str,
    seen_tables: set[str],
) -> tuple[list[Row], list[Table]]:
    required_names = set(required)
    rows: list[Row] = []
    children: list[Table] = []

    for key, raw_schema in properties.items():
        schema, schema_document, schema_dir = resolve(raw_schema, document, base_dir)
        name = f"{row_prefix}{key}"
        description = schema.get("description", "")
        examples = schema.get("examples", [])
        description_codeblock = bool(
            raw_schema.get("x-description-codeblock", False)
            or schema.get("x-description-codeblock", False)
        )

        if schema.get("type") == "array":
            item, item_document, item_dir = resolve(
                schema["items"],
                schema_document,
                schema_dir,
            )
            title = None

            if is_object(item):
                title = ref_name(schema["items"]) or (
                    f"{table_path}.{key}" if table_path else key
                )

            rows.append(
                Row(
                    name=name,
                    type=array_type(item),
                    required=key in required_names,
                    description=description,
                    examples=examples,
                    link=title,
                    description_codeblock=description_codeblock,
                )
            )

            if title is not None and title not in seen_tables:
                seen_tables.add(title)
                child_rows, child_children = collect_rows(
                    item_document,
                    item_dir,
                    item.get("properties", {}),
                    item.get("required", []),
                    "",
                    f"{title}[]",
                    seen_tables,
                )
                children.append(Table(title, child_rows, child_children))

            continue

        if is_object(schema):
            object_path = ref_name(raw_schema) or (
                f"{table_path}.{key}" if table_path else key
            )
            rows.append(
                Row(
                    name=name,
                    type="object",
                    required=key in required_names,
                    description=description,
                    examples=examples,
                    link=object_path,
                    description_codeblock=description_codeblock,
                )
            )

            if object_path not in seen_tables:
                seen_tables.add(object_path)
                child_rows, child_children = collect_rows(
                    schema_document,
                    schema_dir,
                    schema.get("properties", {}),
                    schema.get("required", []),
                    "",
                    object_path,
                    seen_tables,
                )
                children.append(Table(object_path, child_rows, child_children))
            continue

        rows.append(
            Row(
                name=name,
                type=scalar_type(schema),
                required=key in required_names,
                description=description,
                examples=examples,
                description_codeblock=description_codeblock,
            )
        )

    return rows, children


def inline_code(value: str) -> str:
    """Render a literal value as an HTML code element.

    Raw HTML avoids empty or backtick-containing Markdown code spans breaking
    the surrounding table cell. Pipes are escaped so tables stay intact.
    """
    escaped = html.escape(value, quote=False).replace("|", "&#124;")
    return f"<code>{escaped}</code>"


def render_row(row: Row) -> str:
    type_name = inline_code(row.type)

    if row.link is not None:
        type_name += f" of [{inline_code(row.link)}](#{anchor(row.link)})"

    if row.required:
        type_name += '<span style="color: orange" title="required">*</span>'

    examples = "<br>".join(
        inline_code(format_example(example)) for example in row.examples
    )

    return (
        f"| {inline_code(row.name)} | {type_name} "
        f"| {format_description(row.description, row.description_codeblock)} "
        f"| {examples or '-'} |"
    )


def render_table(table: Table, level: int = 2) -> str:
    title = table.title if level == 2 else inline_code(table.title)
    lines = [
        f"{'#' * level} {title}",
        "",
        "| Name | Type | Description | Examples |",
        "| --- | --- | --- | --- |",
    ]

    if table.rows:
        lines.extend(render_row(row) for row in table.rows)
    else:
        lines.append("| | | No properties. | |")

    for child in table.children:
        lines.extend(["", render_table(child, level + 1)])

    return "\n".join(lines)


def render_actions(event_type: str) -> str:
    """Return the per-page action buttons for an event fragment."""
    schema_url = f"{RAW_SCHEMA_BASE}/{event_type}/{event_type}.json"
    history_url = f"{HISTORY_BASE}/{event_type}"
    attributes = "{ data-search-exclude .md-content__button .schema-actions__button target=_blank rel=noopener }"
    return (
        '<div class="schema-actions" markdown>\n\n'
        f'[:material-file-code: <span class="schema-actions__label">View schema</span>]({schema_url})'
        f"{attributes}\n"
        f'[:material-history: <span class="schema-actions__label">View History</span>]({history_url})'
        f"{attributes}\n\n"
        "</div>\n"
    )


def escape_markdown(text: str) -> str:
    """Escape characters that would otherwise change Markdown parsing."""
    return re.sub(
        r"([\\`*_\[\]<>&])",
        lambda match: f"\\{match.group(1)}",
        text,
    )


def recent_commits(
    schema_file: Path,
    limit: int = RECENT_COMMITS_LIMIT,
) -> list[tuple[str, str, str, str]]:
    """Return recent commits touching only the given schema file.

    Each commit is returned as ``(hash, subject, committer, date)``. Merge
    commits are skipped. The git pathspec is limited to the schema itself, so
    changes to generated Markdown and documentation pages are not considered.
    """
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(REPO_DIR),
                "log",
                "--date-order",
                "--no-merges",
                f"-n{limit}",
                "--format=%H%x00%s%x00%cn%x00%cs",
                "--",
                str(schema_file.relative_to(REPO_DIR)),
            ],
            capture_output=True,
            check=True,
            text=True,
            encoding="utf-8",
        )
    except FileNotFoundError, ValueError, subprocess.CalledProcessError:
        return []

    commits = []
    for line in result.stdout.splitlines():
        parts = line.split("\x00")
        if len(parts) == 4:
            commits.append((parts[0], parts[1], parts[2], parts[3]))
    return commits


def render_recent_changes(schema_file: Path) -> str:
    """Return a Markdown list of recent commits for a schema, or an empty string."""
    commits = recent_commits(schema_file)
    if not commits:
        return ""

    lines = ["## Recent Changes", ""]
    for commit_hash, subject, committer, date in commits:
        url = f"{COMMIT_BASE}/{commit_hash}"
        lines.append(
            f"- [{escape_markdown(subject)}]({url}) — "
            f"{escape_markdown(committer)}, on {date}"
        )
    return "\n".join(lines) + "\n"


def build_fragment(
    schema: dict[str, Any],
    event_type: str,
    base_schema: dict[str, Any],
    source_dir: Path,
) -> str:
    base_properties = dict(base_schema["properties"])
    base_properties["event"] = {
        **base_properties["event"],
        "examples": [event_type],
    }
    properties = {**base_properties, **schema.get("properties", {})}
    required = [*base_schema["required"], *schema.get("required", [])]

    rows, children = collect_rows(
        schema, source_dir, properties, required, "", "", set()
    )
    description = schema.get("description", "").strip()

    if not description:
        description = (
            '!!! warning ""\n    This schema currently does not provide a description'
        )

    return (
        f"{render_actions(event_type)}\n"
        f"{description}\n\n{render_table(Table('Properties', rows, children))}\n"
        f"\n{render_recent_changes(source_dir / f'{event_type}.json')}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Render journal schemas as Markdown page fragments.",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("schemas", nargs="+", help="Schema names under schemas/.")
    args = parser.parse_args()

    base_schema = json.loads(EVENT_SCHEMA.read_text(encoding="utf-8"))
    args.output_dir.mkdir(parents=True, exist_ok=True)

    for name in args.schemas:
        source = SCHEMAS_DIR / name / f"{name}.json"
        schema = json.loads(source.read_text(encoding="utf-8"))
        fragment = build_fragment(schema, name, base_schema, source.parent)
        output = args.output_dir / f"{name}.md"
        output.write_text(GENERATED_MARKER + fragment, encoding="utf-8")

    print(f"Generated {len(args.schemas)} page fragments in {args.output_dir}")


if __name__ == "__main__":
    main()
