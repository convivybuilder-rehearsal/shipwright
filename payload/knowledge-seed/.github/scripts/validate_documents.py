#!/usr/bin/env python3
"""Validate the front matter of every Markdown document under projects/.

Each document sits at projects/<project>/<folder>/<name>.md and opens with a
front matter block between two lines that are exactly `---`. The block follows
the simple rules the knowledge repository uses: one `key: value` line per key,
a lowercase key made of letters, digits, hyphens and underscores, a single
space after the colon, a value that neither starts nor ends with a space, and
no `---` inside the block. Inline lists are written as `[a, b]`.

Required fields are id, kind, project, title and status. The id must equal
<project>/<folder>/<name without .md> and the project must equal the first
folder under projects/.

Usage: python3 .github/scripts/validate_documents.py [repository root]
"""
from __future__ import annotations

import pathlib
import re
import sys

REQUIRED = ("id", "kind", "project", "title", "status")
KEY_LINE = re.compile(r"^([a-z0-9_-]+): (.+)$")


def parse_frontmatter(text: str) -> tuple[dict[str, object] | None, list[str]]:
    errors: list[str] = []
    if any(ch not in " \t\n" and not ch.isprintable() for ch in text):
        errors.append("contains a character that is not printable, a space, a tab or a line feed")
    lines = text.split("\n")
    if not lines or lines[0] != "---":
        return None, errors + ["first line is not ---"]
    closing = next((i for i in range(1, len(lines)) if lines[i] == "---"), None)
    if closing is None:
        return None, errors + ["front matter has no closing --- line"]
    fields: dict[str, object] = {}
    for number, line in enumerate(lines[1:closing], start=2):
        if "---" in line:
            errors.append(f"line {number}: front matter line contains ---")
            continue
        match = KEY_LINE.match(line)
        if not match:
            errors.append(f"line {number}: {line!r} is not exactly 'key: value'")
            continue
        key, value = match.groups()
        if value != value.strip() or not value:
            errors.append(f"line {number}: value of {key!r} starts or ends with a space or is empty")
            continue
        if key in fields:
            errors.append(f"line {number}: key {key!r} appears more than once")
            continue
        if value.startswith("[") and value.endswith("]"):
            fields[key] = [item.strip() for item in value[1:-1].split(",") if item.strip()]
        else:
            fields[key] = value.strip('"')
    return fields, errors


def validate(root: pathlib.Path) -> list[str]:
    projects = root / "projects"
    if not projects.is_dir():
        return [f"{projects}: no projects directory"]
    documents = sorted(projects.rglob("*.md"))
    if not documents:
        return [f"{projects}: no documents to validate"]
    problems: list[str] = []
    for path in documents:
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as err:
            problems.append(f"{rel}: is not valid UTF-8 ({err})")
            continue
        fields, errors = parse_frontmatter(text)
        for error in errors:
            problems.append(f"{rel}: {error}")
        if fields is None:
            continue
        for field in REQUIRED:
            if not fields.get(field):
                problems.append(f"{rel}: missing required field {field}")
        parts = path.relative_to(projects).parts
        if len(parts) < 3:
            problems.append(f"{rel}: a document belongs at projects/<project>/<folder>/<name>.md")
            continue
        expected_id = f"{parts[0]}/{parts[1]}/{path.stem}"
        if fields.get("id") != expected_id:
            problems.append(f"{rel}: id {fields.get('id')!r} does not match {expected_id!r}")
        if fields.get("project") != parts[0]:
            problems.append(f"{rel}: project {fields.get('project')!r} does not match {parts[0]!r}")
    return problems


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parents[2]
    problems = validate(root)
    if problems:
        print("validate: FAIL")
        for problem in problems:
            print(f"  {problem}")
        return 1
    count = len(list((root / "projects").rglob("*.md")))
    print(f"validate: ok: {count} document(s) checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
