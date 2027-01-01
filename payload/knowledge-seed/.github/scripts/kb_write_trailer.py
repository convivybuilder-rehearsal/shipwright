#!/usr/bin/env python3
"""Require every commit on a kb/ pull request branch to carry KB-Write:.

The workflow passes the pull request's head branch and commit range in
GITHUB_HEAD_REF, BASE_SHA and HEAD_SHA. Pull requests from branches not named
kb/ pass without a commit check, because the trailer is required only for
knowledge writes proposed through the Library's tools.

Usage: python3 .github/scripts/kb_write_trailer.py [repository root]
"""
from __future__ import annotations

import os
import pathlib
import re
import subprocess
import sys

TRAILER = re.compile(r"^KB-Write:[ \t]*\S")


def git(root: pathlib.Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(root), *args],
                          capture_output=True, text=True, check=False)


def main(argv: list[str]) -> int:
    root = pathlib.Path(argv[0]) if argv else pathlib.Path(__file__).resolve().parents[2]
    head_ref = os.environ.get("GITHUB_HEAD_REF", "")
    if not head_ref.startswith("kb/"):
        print(f"kb-write-trailer: {head_ref or 'this pull request'} is not on a kb/ branch; "
              "no KB-Write: trailer is required")
        return 0
    base = os.environ.get("BASE_SHA", "").strip()
    head = os.environ.get("HEAD_SHA", "").strip() or "HEAD"
    if not base:
        print("kb-write-trailer: BASE_SHA is not set, so the pull request's commits cannot be listed",
              file=sys.stderr)
        return 2
    listed = git(root, "rev-list", f"{base}..{head}")
    if listed.returncode != 0:
        print(f"kb-write-trailer: could not list commits in {base}..{head}: "
              f"{listed.stderr.strip()}", file=sys.stderr)
        return 2
    commits = [line for line in listed.stdout.splitlines() if line.strip()]
    missing: list[str] = []
    for sha in commits:
        message = git(root, "show", "-s", "--format=%B", sha)
        if message.returncode != 0:
            print(f"kb-write-trailer: could not read commit {sha}: {message.stderr.strip()}",
                  file=sys.stderr)
            return 2
        if not any(TRAILER.match(line.rstrip("\r")) for line in message.stdout.split("\n")):
            subject = git(root, "show", "-s", "--format=%s", sha).stdout.strip()
            missing.append(f"{sha[:12]} {subject}")
    if missing:
        print("kb-write-trailer: FAIL: these commits have no KB-Write: trailer")
        for entry in missing:
            print(f"  {entry}")
        return 1
    print(f"kb-write-trailer: ok: {len(commits)} commit(s) carry a KB-Write: trailer")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
