#!/usr/bin/env python3
"""Finds the listing a pull request adds or changes, and checks that it
changes nothing else.

    tools/check-changes.py [--base REV] [--head REV] [--json FILE] [--github-output FILE]

Compares REV `--base` (default HEAD^1, the base branch in the merge
commit a pull_request workflow checks out) with `--head` (default
HEAD). A submission changes one listing,
`listings/<vendor>/<device>/<firmware>/`, and in it only the files a
listing holds: the bundle (manifest.json, results.json, report.html,
junit.xml, pics.toml, captures/*.pcapng, and for AVB Wireless
wireless/air.pcapng and wireless/wired.pcapng, or .pcap),
submission.toml and status.toml. A listing already in the base
branch is evidence that has been reviewed, so a change to it may only
add or change its status.toml. A pull request that changes nothing
in a listing folder is not a submission, and passes.

Prints the listing and the problems, as Markdown that also reads as
plain text. With --json, writes
`{"passed": bool, "listing": str or null, "changes": [{"status": str, "path": str}], "problems": [str]}`;
with --github-output, appends `listing=<folder>` when the pull request
changes exactly one listing.

Exits 0 when there is no problem, 1 when there is one, 2 when git fails.

Python 3.11 standard library only.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import listinglib  # noqa: E402

#: Git file modes that are not a regular file: a symbolic link and a submodule.
REFUSED_MODES = {"120000": "a symbolic link", "160000": "a submodule"}


@dataclass(frozen=True)
class Change:
    """One changed path, from `git diff --raw`."""

    status: str
    path: str
    new_mode: str = "100644"


@dataclass
class Outcome:
    """What the changes come to."""

    listing: str | None
    problems: list[str]

    @property
    def passed(self) -> bool:
        return not self.problems


def listing_of(path: str) -> str | None:
    """The listing folder a path is in, or None if it is in none."""
    parts = path.split("/")
    if len(parts) < 5 or parts[0] != listinglib.LISTINGS_FOLDER:
        return None
    return "/".join(parts[:4])


def classify(changes: list[Change], listing_in_base) -> Outcome:
    """Checks the changes. `listing_in_base(folder)` says whether a
    listing folder is already in the base branch."""
    listings = sorted({listing_of(change.path) for change in changes} - {None})
    if not listings:
        return Outcome(listing=None, problems=[])
    problems = []
    if len(listings) > 1:
        problems.append(
            "changes more than one listing ("
            + ", ".join(f"`{listing}`" for listing in listings)
            + "): open one pull request per listing"
        )
    for change in changes:
        if listing_of(change.path) is None:
            problems.append(
                f"changes `{change.path}`, outside the listing: a submission changes only its own listing"
            )
    for listing in listings:
        problems += _check_listing_changes(
            listing,
            [change for change in changes if listing_of(change.path) == listing],
            listing_in_base(listing),
        )
    return Outcome(listing=listings[0] if len(listings) == 1 else None, problems=problems)


def _check_listing_changes(listing: str, changes: list[Change], in_base: bool) -> list[str]:
    problems = []
    for name in listing.split("/")[1:]:
        if not listinglib.NAME_PATTERN.fullmatch(name):
            problems.append(
                f"folder `{name}` in `{listing}` must be lowercase letters and digits joined by hyphens"
            )
    for change in changes:
        relative = change.path[len(listing) + 1 :]
        if change.status != "D" and change.new_mode in REFUSED_MODES:
            problems.append(f"`{change.path}` is {REFUSED_MODES[change.new_mode]}; a listing holds files only")
        elif not listinglib.is_allowed_file(relative):
            problems.append(
                f"`{change.path}` is not a file a listing holds (the bundle's files, "
                "captures/*.pcapng, wireless/air.pcapng and wireless/wired.pcapng or .pcap, "
                "submission.toml and status.toml)"
            )
        elif change.status == "D":
            problems.append(
                f"removes `{change.path}`: a listed device is withdrawn in its status.toml, not removed"
            )
        elif in_base and relative != "status.toml":
            problems.append(
                f"changes `{change.path}` of a listing already in the repository: "
                "its bundle stays as it was reviewed, so list a new firmware version instead"
            )
    return problems


def parse_raw_diff(output: bytes) -> list[Change]:
    """The changes in the output of `git diff --raw -z --no-renames`."""
    fields = output.split(b"\0")
    changes = []
    index = 0
    while index + 1 < len(fields) and fields[index]:
        metadata = fields[index].decode("utf-8", "replace").lstrip(":").split()
        path = fields[index + 1].decode("utf-8", "replace")
        if len(metadata) < 5:
            raise ValueError(f"unexpected git diff output: {fields[index]!r}")
        changes.append(Change(status=metadata[4][:1], path=path, new_mode=metadata[1]))
        index += 2
    return changes


def _names_are_valid(listing: str) -> bool:
    """Whether every folder name of a listing is a valid name, so that it
    is safe to hand to the next steps."""
    return all(listinglib.NAME_PATTERN.fullmatch(name) for name in listing.split("/")[1:])


def git(*arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *arguments], capture_output=True, check=False)


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Checks what a pull request changes.")
    parser.add_argument("--base", default="HEAD^1", help="the base branch's commit (default HEAD^1)")
    parser.add_argument("--head", default="HEAD", help="the pull request's commit (default HEAD)")
    parser.add_argument("--json", type=Path, metavar="FILE", help="also write the result as JSON")
    parser.add_argument("--github-output", type=Path, metavar="FILE", help="append `listing=` to FILE")
    options = parser.parse_args(arguments)

    diff = git("-c", "core.quotePath=false", "diff", "--raw", "-z", "--no-renames", options.base, options.head, "--")
    if diff.returncode != 0:
        print(f"git diff failed: {diff.stderr.decode('utf-8', 'replace').strip()}", file=sys.stderr)
        return 2
    try:
        changes = parse_raw_diff(diff.stdout)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    def listing_in_base(listing: str) -> bool:
        return git("cat-file", "-e", f"{options.base}:{listing}").returncode == 0

    outcome = classify(changes, listing_in_base)
    if outcome.listing is None and outcome.passed:
        print("No listing changed: not a submission.")
    elif outcome.listing:
        print(f"Listing: {outcome.listing}")
    if outcome.problems:
        print(f"{len(outcome.problems)} {'problem' if len(outcome.problems) == 1 else 'problems'}:")
    for problem in outcome.problems:
        print(f"- {problem}")

    if options.json:
        result = {
            "passed": outcome.passed,
            "listing": outcome.listing,
            "changes": [{"status": change.status, "path": change.path} for change in changes],
            "problems": outcome.problems,
        }
        options.json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if options.github_output and outcome.listing and _names_are_valid(outcome.listing):
        with options.github_output.open("a", encoding="utf-8") as output:
            output.write(f"listing={outcome.listing}\n")
    return 0 if outcome.passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
