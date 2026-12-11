#!/usr/bin/env python3
"""
gen_page_fragment [path to schema JSON]

Prints the markdown fragment to stdout.
Any errors result in a non-zero exit code.
"""

import json
from os.path import basename
import sys
from pathlib import Path
from typing import Any

# Static properties inherited from _Event.json
INHERITED_PROPERTIES = {
    "timestamp": {
        "title": "timestamp",
        "description": "Timestamp in UTC, ISO 8601",
        "type": "string",
        "format": "date-time",
        "examples": [
            "2022-09-11T22:00:45Z",
            "2022-09-12T08:54:21Z",
            "2022-09-12T08:54:24Z",
        ],
    },
    "event": {
        "title": "event",
        "type": "string",
        "examples": [
            "AfmuRepairs",
            "FSDJump",
            "Location",
        ],
    },
}

INHERITED_REQUIRED = {"timestamp", "event"}


def markdown_cell(value: str) -> str:
    """Escape characters that would break a Markdown table."""
    return (
        value.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\n", " ")
        .replace("\r", "")
    )


def inline_code(value: str) -> str:
    """Format a value as inline Markdown code."""
    delimiter = "`"
    while delimiter in value:
        delimiter += "`"

    padding = " " if value.startswith("`") or value.endswith("`") else ""
    return f"{delimiter}{padding}{value}{padding}{delimiter}"


def format_type(prop: dict[str, Any]) -> str:
    """Extract a readable type representation."""
    prop_type = prop.get("type")

    if isinstance(prop_type, list):
        return " | ".join(prop_type)

    if prop_type:
        return str(prop_type)

    if "$ref" in prop:
        return f"Reference: {prop['$ref']}"

    return "—"


def format_examples(prop: dict[str, Any]) -> str:
    """Format examples as comma-separated inline code values."""
    examples = prop.get("examples", [])

    if not isinstance(examples, list):
        return ""

    formatted = []

    for example in examples:
        value = json.dumps(
            example,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        formatted.append(inline_code(value))

    return ", ".join(formatted)


REQUIRED_FRAGMENT = '<span style="color: orange" title="required" >*</span>'


def generate_markdown(schema: dict[str, Any], event_type: str) -> str:
    """Generate the Markdown documentation fragment."""

    lines: list[str] = []

    # Description
    if "description" in schema and len(schema["description"]) > 0:
        description = schema["description"]
        if not isinstance(description, str):
            raise ValueError("description must be a string")
        lines.append(description)
    else:
        lines.append('!!! "warning"')
        lines.append("    This schema currently does not provide a description")

    # It is possible for schemas to not declare any properties (e.g. CockpitBreached)
    properties = schema.get("properties", {})

    required: list[str] = schema.get("required", [])

    # Property table
    lines.append("## Properties")
    lines.append("")
    lines.append("| Property | Type | Description | Examples |")
    lines.append("|---|---|---|---|---|")
    # Always present items
    lines.append(
        f"| `timestamp`{REQUIRED_FRAGMENT} | `string` | RFC3339-compliant Zulu-time Timestamp | `2022-09-11T22:00:45Z`, `2022-09-12T08:54:21Z` |"
    )
    lines.append(
        f"| `event`{REQUIRED_FRAGMENT} | `string` | always `{event_type}` | `{event_type}` |"
    )

    for name, prop in properties.items():
        if name in ["event", "timestamp"]:
            continue

        if not isinstance(prop, dict):
            raise ValueError(f"Property '{name}' must be an object")

        title = prop.get("title", name)
        prop_type = format_type(prop)
        is_required = name in required

        title_cell = f"`{title}`"
        if is_required:
            title_cell += REQUIRED_FRAGMENT

        prop_description = prop.get("description", "")
        examples = format_examples(prop)

        row: list[str] = [
            title_cell,
            inline_code(markdown_cell(prop_type)),
            markdown_cell(str(prop_description)),
            examples,
        ]

        lines.append("| " + " | ".join(row) + " |")

    lines.append("")

    return "\n".join(lines)


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "Usage: gen_page_fragment [path to schema JSON]",
            file=sys.stderr,
        )
        return 1

    path = Path(sys.argv[1])

    try:
        with path.open("r", encoding="utf-8") as file:
            schema = json.load(file)

        if not isinstance(schema, dict):
            raise ValueError("Schema root must be a JSON object")

        properties = schema.get("properties", {})

        if not isinstance(properties, dict):
            raise ValueError("'properties' must be an object")

        required = schema.get("required", [])

        if not isinstance(required, list):
            raise ValueError("'required' must be an array")

        markdown = generate_markdown(schema, path.stem.removesuffix(".json"))

        print(markdown)
        return 0

    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
