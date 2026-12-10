#!/usr/bin/env python3
"""Checks a listing's submission.toml and status.toml.

    tools/validate-submission.py PATH... [--json FILE] [--markdown]

Each PATH is a listing folder, `listings/<vendor>/<device>/<firmware>/`,
or a single submission.toml or status.toml. For a folder it checks both
files (status.toml may be missing: the listing is submitted, not listed
yet), that the folder names match the vendor, device and firmware, that
the profiles and firmware match the bundle's manifest.json, and that a
superseded listing names a firmware listed beside it.

Prints one line per problem. With --json, also writes
`{"passed": bool, "problems": [str]}` to FILE; with --markdown, prints
a Markdown summary instead of lines, for $GITHUB_STEP_SUMMARY.

Exits 0 when there is no problem, 1 when there is one, 2 when a PATH is
neither a folder nor one of the two files.

Python 3.11 standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import listinglib  # noqa: E402


def check_path(path: Path) -> list[str]:
    """The problems found at one PATH."""
    if path.is_dir():
        return listinglib.check_listing(path)
    if path.name == "submission.toml":
        data, problems = listinglib.read_toml(path)
        return problems if data is None else listinglib.check_submission(data)
    if path.name == "status.toml":
        data, problems = listinglib.read_toml(path)
        return problems if data is None else listinglib.check_status(data)
    raise ValueError(f"{path} is neither a listing folder, a submission.toml nor a status.toml")


def markdown(results: dict[str, list[str]]) -> str:
    """The summary for $GITHUB_STEP_SUMMARY."""
    lines = ["## submission.toml and status.toml", ""]
    for path, problems in results.items():
        if not problems:
            lines.append(f"- `{path}`: no problems")
            continue
        lines.append(f"- `{path}`: {len(problems)} {'problem' if len(problems) == 1 else 'problems'}")
        for problem in problems:
            lines.append(f"  - {problem}")
    lines.append("")
    return "\n".join(lines)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description="Checks a listing's submission.toml and status.toml."
    )
    parser.add_argument("paths", nargs="+", type=Path, metavar="PATH")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the result as JSON")
    parser.add_argument("--markdown", action="store_true", help="print a Markdown summary")
    options = parser.parse_args(arguments)

    results: dict[str, list[str]] = {}
    for path in options.paths:
        try:
            results[str(path)] = check_path(path)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 2

    all_problems = [f"{path}: {problem}" for path, problems in results.items() for problem in problems]
    if options.markdown:
        print(markdown(results))
    else:
        for path, problems in results.items():
            print(f"{path}: ok" if not problems else "\n".join(f"{path}: {problem}" for problem in problems))
    if options.json:
        options.json.write_text(
            json.dumps({"passed": not all_problems, "problems": all_problems}, indent=2) + "\n",
            encoding="utf-8",
        )
    return 1 if all_problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
