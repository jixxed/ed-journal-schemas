#!/usr/bin/env python3
"""
gen_card_fragment [path to schema JSON]

Prints the markdown fragment to stdout.
Any errors result in a non-zero exit code.
"""

import json
import sys
from pathlib import Path
from typing import Any


def trim_string(text: str, max_length: int = 120) -> str:
    return text[:max_length] + "…" if len(text) > max_length else text


def generate_markdown(schema: dict[str, Any], event_type: str) -> str:
    """Generate the Markdown documentation fragment."""

    description = schema.get("description", "")
    if not isinstance(description, str):
        raise ValueError("description must be a string")
    description = trim_string(description)

    return "\n".join(
        [
            f"-   ### [{event_type} :material-arrow-right:](./{event_type}.md){{ .md-button }}",
            "",
            f"    {description}  ",
            "",
        ]
    )


def main() -> int:
    if len(sys.argv) != 2:
        print(
            "Usage: gen_card_fragment [path to schema JSON]",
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

        markdown = generate_markdown(schema, path.stem.removesuffix(".json"))

        print(markdown)
        return 0

    except (OSError, json.JSONDecodeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
