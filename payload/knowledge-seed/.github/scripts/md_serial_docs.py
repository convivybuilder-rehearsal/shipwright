#!/usr/bin/env python3
"""Check that knowledge documents are written in one Markdown serialisation.

The rules are modest and match the starter set: UTF-8 without a byte-order
mark, LF line endings, a single final newline, no trailing whitespace on any
line, no more than one blank line in a row, and a front matter block followed
by one blank line.

Usage: python3 .github/scripts/md_serial_docs.py [repository root]
"""
from __future__ import annotations

import pathlib
import sys


def check_document(path: pathlib.Path, root: pathlib.Path) -> list[str]:
    rel = path.relative_to(root).as_posix()
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as err:
        return [f"{rel}: is not valid UTF-8 ({err})"]
    problems: list[str] = []
    if text.startswith("\ufeff"):
        problems.append(f"{rel}: starts with a byte-order mark")
        text = text.lstrip("\ufeff")
    if not text:
        return problems + [f"{rel}: is empty"]
    if "\r" in text:
        problems.append(f"{rel}: contains a carriage return; use LF line endings")
    if not text.endswith("\n"):
        problems.append(f"{rel}: does not end with a newline")
    elif text.endswith("\n\n"):
        problems.append(f"{rel}: ends with a blank line; keep exactly one final newline")
    if any(ch not in "\n\t" and not ch.isprintable() for ch in text):
        problems.append(f"{rel}: contains a control character")
    lines = text.split("\n")
    for number, line in enumerate(lines[:-1] if text.endswith("\n") else lines, start=1):
        if line != line.rstrip(" \t"):
            problems.append(f"{rel}:{number}: trailing whitespace")
    if "\n\n\n" in text:
        problems.append(f"{rel}: has more than one blank line in a row")
    if lines[0] == "---":
        closing = next((i for i in range(1, len(lines)) if lines[i] == "---"), None)
        if closing is None:
            problems.append(f"{rel}: front matter has no closing --- line")
        elif closing + 1 >= len(lines) or lines[closing + 1] != "":
            problems.append(f"{rel}: front matter is not followed by a blank line")
    return problems


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parents[2]
    documents: list[pathlib.Path] = []
    for folder in ("projects", "machine"):
        base = root / folder
        if base.is_dir():
            documents.extend(sorted(base.rglob("*.md")))
    if not documents:
        print("md-serial-docs: FAIL")
        print("  no Markdown documents found under projects/ or machine/")
        return 1
    problems: list[str] = []
    for path in documents:
        problems.extend(check_document(path, root))
    if problems:
        print("md-serial-docs: FAIL")
        for problem in problems:
            print(f"  {problem}")
        return 1
    print(f"md-serial-docs: ok: {len(documents)} document(s) checked")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
