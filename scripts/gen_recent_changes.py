#!/usr/bin/env python3
"""
gen_recent_changes --output FILE

Writes the Recent Changes page from the git history of the schemas directory.

NOTE: This script was implemented with the help of generative AI, using Opencode with Big Pickle. 0rwx:WRITE
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
SCHEMAS_DIR = REPO_DIR / "schemas"
COMMIT_BASE = "https://github.com/jixxed/ed-journal-schemas/commit"
DEFAULT_LIMIT = 100
GRID_STYLE = (
    "grid-template-columns: repeat(auto-fill,minmax(min(100%,15rem),15rem));"
    "justify-content: start;"
)
FRONTMATTER = """---
title: Recent Changes
icon: octicons/git-merge-16
weight: -5
toc_top_level: true
search:
  exclude: true # no point searching the Changes page as the information is primarily present in each Event's page
---

Below is a time-descending list of recent commits that update the Journal schemas
"""


def inline_code(text: str) -> str:
    """Return text as Markdown inline code, using a fence that cannot clash."""
    fence = "`"
    while fence in text:
        fence += "`"
    if text.startswith("`") or text.endswith("`"):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def escape_markdown(text: str) -> str:
    """Escape characters that would otherwise change Markdown parsing."""
    return re.sub(
        r"([\\`*_\[\]<>&])",
        lambda match: f"\\{match.group(1)}",
        text,
    )


def git(*args: str) -> str:
    """Run git in the repository and return its standard output."""
    result = subprocess.run(
        ["git", "-C", str(REPO_DIR), *args],
        capture_output=True,
        check=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout


def recent_commits(limit: int) -> list[dict[str, str]]:
    """Return metadata for the most recent commits touching schemas."""
    output = git(
        "log",
        "--date-order",
        "--no-merges",
        f"-n{limit}",
        "--format=%H%x00%an%x00%cs%x00%s%x00%b%x00",
        "--",
        "schemas",
    )

    fields = output.split("\x00")
    commits = []
    for index in range(0, len(fields) - 4, 5):
        commit_hash = fields[index].strip("\n")
        author = fields[index + 1]
        date = fields[index + 2]
        subject = fields[index + 3]
        body = fields[index + 4].strip()

        if not commit_hash:
            continue

        commits.append(
            {
                "hash": commit_hash,
                "author": author,
                "date": date,
                "subject": subject,
                "body": body,
            }
        )
    return commits


def changed_files(limit: int) -> dict[str, list[str]]:
    """Return the files changed by each recent commit touching schemas."""
    output = git(
        "log",
        "--date-order",
        "--no-merges",
        f"-n{limit}",
        "--name-only",
        "--format=%H",
        "--",
        "schemas",
    )

    files_by_commit: dict[str, list[str]] = {}
    current: str | None = None
    for line in output.splitlines():
        line = line.strip()
        if not line:
            continue

        if re.fullmatch(r"[0-9a-f]{40,64}", line):
            current = line
            files_by_commit[current] = []
        elif current is not None:
            files_by_commit[current].append(line)

    return files_by_commit


def schema_names() -> set[str]:
    """Return the current event schema names, excluding common definitions."""
    return {
        path.parent.name
        for path in SCHEMAS_DIR.glob("*/*.json")
        if path.parent.name != "common"
    }


def affected_schemas(files: list[str], known_schemas: set[str]) -> list[str]:
    """Return the sorted current schemas changed by a commit."""
    names = set()
    for file in files:
        parts = Path(file).parts
        if len(parts) >= 2 and parts[0] == "schemas" and parts[1] in known_schemas:
            names.add(parts[1])
    return sorted(names)


def render(commits: list[dict[str, str]], files_by_commit: dict[str, list[str]]) -> str:
    """Render the Recent Changes page."""
    known_schemas = schema_names()
    lines = [FRONTMATTER.rstrip("\n")]

    current_month = None
    for commit in commits:
        month = commit["date"][:7]
        if month != current_month:
            lines.extend(["", f"# {month}"])
            current_month = month

        lines.extend(
            [
                "",
                f"## {inline_code(commit['subject'])} "
                f"[:material-history:]({COMMIT_BASE}/{commit['hash']})"
                "{ target=_blank rel=noopener }",
                "",
            ]
        )

        if commit["body"]:
            lines.append(f"{commit['body']}  ")
        lines.append(
            f"_Committed by {escape_markdown(commit['author'])} on {commit['date']}_"
        )

        schemas = affected_schemas(
            files_by_commit.get(commit["hash"], []),
            known_schemas,
        )
        if schemas:
            lines.extend(
                [
                    "",
                    f'<div class="grid cards" style="{GRID_STYLE}" markdown>',
                    "",
                ]
            )
            lines.extend(
                f'--8<-- "gen/card_fragments/{name}.fragment.md"' for name in schemas
            )
            lines.extend(["", "</div>"])

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render the Recent Changes page from git history.",
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    args = parser.parse_args()

    try:
        commits = recent_commits(args.limit)
        files_by_commit = changed_files(args.limit)
    except (FileNotFoundError, subprocess.CalledProcessError) as error:
        print(f"Error: unable to read git history: {error}", file=sys.stderr)
        return 1

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(commits, files_by_commit), encoding="utf-8")
    print(f"Generated {args.output} with {len(commits)} commits")
    return 0


if __name__ == "__main__":
    sys.exit(main())
