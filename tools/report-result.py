#!/usr/bin/env python3
"""Posts the check's result on its pull request, and sets its label.

    tools/report-result.py --artifact DIR [--dry-run]

Runs in the report workflow, which starts when the check workflow ends.
DIR holds the check's artifact: `pr-number`, `steps.json`,
`changes.json`, `tool.json`, `result.json` (from `tslan-cert verify
--json`) and `submission.json`.

The artifact comes from a run on a pull request, which may come from
anyone, so it is untrusted data: this script only reads it, with size
limits, as JSON and text; it escapes every string it puts in the
comment; and before it writes anything it checks the artifact against
what GitHub itself says:

- the pull request named in `pr-number` is open and its head is the
  commit the check ran on (HEAD_SHA, from the workflow_run event), so a
  run cannot speak for another pull request;
- the pull request's files, as GitHub lists them, are all in one
  listing and are files a listing holds. A pull request that changes
  anything else, such as a workflow or a tool, may have changed the
  check itself, so it never gets `checks passed`.

It then posts one comment, or updates the one it posted before, and
sets the label `checks passed` or `checks failed`, removing the other.
A pull request that changes no listing is not a submission: it gets no
comment and no label.

Environment: GITHUB_TOKEN, GITHUB_REPOSITORY, GITHUB_API_URL (default
https://api.github.com), HEAD_SHA, CONCLUSION (the check run's
conclusion) and RUN_URL (the check run's page). With --dry-run it reads
the pull request from GitHub but prints the comment and labels instead
of writing them.

Exits 0 when it has reported (or had nothing to report), 1 on an error.

Python 3.11 standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import listinglib  # noqa: E402

MARKER = "<!-- tslan-cert-check -->"
PASSED_LABEL = "checks passed"
FAILED_LABEL = "checks failed"
COMMENT_AUTHOR = "github-actions[bot]"
STEPS = ("changes", "tool", "verify", "submission")
VERDICTS = ("PASS", "FAIL", "WARN", "INCONCLUSIVE", "NOT APPLICABLE", "DECLARED")

#: The most the script reads of each file of the artifact.
FILE_LIMIT = 4 * 1024 * 1024
#: The most of one untrusted string that goes into the comment.
TEXT_LIMIT = 500
#: The most rows of each table in the comment.
ROW_LIMIT = 300
#: GitHub refuses a comment longer than 65536 characters.
COMMENT_LIMIT = 60000


class ReportError(Exception):
    """Something that stops the report."""


@dataclass
class Artifact:
    """The check's artifact, read as data."""

    pr_number: int
    steps: dict = field(default_factory=dict)
    changes: dict | None = None
    tool: dict | None = None
    result: dict | None = None
    submission: dict | None = None


def read_limited(path: Path, limit: int) -> bytes | None:
    """A file's bytes, or None if it is missing, not a regular file or too big."""
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as file:
        data = file.read(limit + 1)
    return None if len(data) > limit else data


def read_object(folder: Path, name: str) -> dict | None:
    data = read_limited(folder / name, FILE_LIMIT)
    if data is None:
        return None
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_artifact(folder: Path) -> Artifact:
    """Reads the artifact; only `pr-number` must be there and well formed."""
    data = read_limited(folder / "pr-number", 32)
    text = data.decode("ascii", "replace").strip() if data is not None else ""
    if not re.fullmatch(r"[1-9][0-9]{0,9}", text):
        raise ReportError("the artifact's pr-number is missing or is not a pull request number")
    steps = read_object(folder, "steps.json") or {}
    return Artifact(
        pr_number=int(text),
        steps={step: steps.get(step) for step in STEPS if isinstance(steps.get(step), str)},
        changes=read_object(folder, "changes.json"),
        tool=read_object(folder, "tool.json"),
        result=read_object(folder, "result.json"),
        submission=read_object(folder, "submission.json"),
    )


def text(value: object, limit: int = TEXT_LIMIT) -> str:
    """An untrusted string, made safe for one Markdown table cell: one
    line, HTML and Markdown escaped, and with no @mention."""
    plain = " ".join(str(value).split())
    if len(plain) > limit:
        plain = plain[: limit - 3] + "..."
    escaped = []
    for character in plain:
        if character == "&":
            escaped.append("&amp;")
        elif character == "<":
            escaped.append("&lt;")
        elif character == ">":
            escaped.append("&gt;")
        elif character == "@":
            escaped.append("@​")
        elif character in "\\`*_[]()!|~#":
            escaped.append("\\" + character)
        else:
            escaped.append(character)
    return "".join(escaped)


def check_pull_request_files(files: list[dict]) -> tuple[str | None, list[str]]:
    """The listing a pull request changes, as GitHub lists its files, and
    the reasons the check's own result cannot be trusted."""
    paths = []
    for entry in files:
        for key in ("filename", "previous_filename"):
            if isinstance(entry.get(key), str):
                paths.append(entry[key])
    listings = sorted({_listing_of(path) for path in paths} - {None})
    if not listings:
        return None, []
    problems = []
    if len(listings) > 1:
        problems.append("it changes more than one listing")
    for path in paths:
        listing = _listing_of(path)
        if listing is None:
            problems.append(f"it changes {path}, outside the listing")
        elif not all(listinglib.NAME_PATTERN.fullmatch(name) for name in listing.split("/")[1:]):
            problems.append(f"{listing} is not a valid listing folder")
        elif not listinglib.is_allowed_file(path[len(listing) + 1 :]):
            problems.append(f"{path} is not a file a listing holds")
    return (listings[0] if len(listings) == 1 else None), problems


def _listing_of(path: str) -> str | None:
    parts = path.split("/")
    if len(parts) < 5 or parts[0] != listinglib.LISTINGS_FOLDER:
        return None
    return "/".join(parts[:4])


@dataclass
class Row:
    """One row of the comment's table of checks."""

    name: str
    passed: bool | None
    detail: str


def result_rows(artifact: Artifact, trust_problems: list[str]) -> list[Row]:
    """The rows of the comment's table, in the order the check ran."""
    rows = []
    changes = artifact.changes or {}
    change_problems = [problem for problem in changes.get("problems", []) if isinstance(problem, str)]
    if trust_problems:
        rows.append(
            Row(
                "Pull request files",
                False,
                "GitHub lists files beyond one listing, so this result cannot be trusted: "
                + "; ".join(trust_problems),
            )
        )
    if artifact.changes is None:
        rows.append(Row("Changes", None, "no result: see the workflow run"))
    else:
        rows.append(
            Row(
                "Changes",
                changes.get("passed") is True,
                "; ".join(change_problems) if change_problems else "one listing, and only the files a listing holds",
            )
        )

    tool = artifact.tool
    if tool is None:
        rows.append(Row("tslan-cert release", None, "not installed: see the workflow run"))
    else:
        version = tool.get("version") or "unknown version"
        detail = tool.get("detail") or ""
        rows.append(Row("tslan-cert release", tool.get("installed") is True, f"{version}: {detail}".rstrip(": ")))

    result = artifact.result
    checks = result.get("checks") if isinstance(result, dict) else None
    if isinstance(checks, list) and checks:
        for check in checks[:ROW_LIMIT]:
            if isinstance(check, dict):
                rows.append(
                    Row(f"verify: {check.get('name', '?')}", check.get("passed") is True, str(check.get("detail", "")))
                )
    else:
        rows.append(Row("tslan-cert verify", None, "did not run or gave no result: see the workflow run"))

    submission = artifact.submission
    if submission is None:
        rows.append(Row("submission.toml", None, "not checked: see the workflow run"))
    else:
        problems = [problem for problem in submission.get("problems", []) if isinstance(problem, str)]
        rows.append(Row("submission.toml", submission.get("passed") is True, "; ".join(problems)))
    return rows


def has_passed(artifact: Artifact, conclusion: str, trust_problems: list[str]) -> bool:
    """Whether every part of the check passed. Anything missing is a failure."""
    result = artifact.result or {}
    return (
        conclusion == "success"
        and not trust_problems
        and all(artifact.steps.get(step) == "success" for step in STEPS)
        and (artifact.changes or {}).get("passed") is True
        and (artifact.tool or {}).get("installed") is True
        and result.get("passed") is True
        and (artifact.submission or {}).get("passed") is True
    )


def requirement_lines(artifact: Artifact) -> list[str]:
    result = artifact.result or {}
    requirements = result.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        return []
    counts: dict[str, int] = {}
    rows = []
    for requirement in requirements:
        if not isinstance(requirement, dict):
            continue
        verdict = str(requirement.get("verdict", ""))
        counts[verdict] = counts.get(verdict, 0) + 1
        if len(rows) < ROW_LIMIT:
            rows.append(f"| {text(requirement.get('id', '?'), 60)} | {text(verdict, 40)} |")
    summary = ", ".join(
        f"{counts[verdict]} {verdict}" for verdict in [*VERDICTS, *sorted(set(counts) - set(VERDICTS))] if verdict in counts
    )
    lines = [
        f"<details><summary>Requirements: {text(summary, 300)}</summary>",
        "",
        "| Requirement | Verdict |",
        "|---|---|",
        *rows,
    ]
    if len(requirements) > len(rows):
        lines.append(f"\n{len(requirements) - len(rows)} more in the workflow run.")
    lines += ["", "</details>"]
    return lines


def render(artifact: Artifact, listing: str, passed: bool, rows: list[Row], head_sha: str, run_url: str) -> str:
    """The comment."""
    tool = artifact.tool or {}
    version = tool.get("version") if isinstance(tool.get("version"), str) else None
    lines = [
        MARKER,
        f"### Bundle check: {'passed' if passed else 'failed'}",
        "",
        f"Listing {_listing_text(listing)}"
        + (f", checked with tslan-cert {text(version, 40)}" if version else "")
        + f", at commit {head_sha[:12]}.",
        "",
        "| Check | Result | Detail |",
        "|---|---|---|",
    ]
    for row in rows:
        result = "passed" if row.passed else ("failed" if row.passed is False else "not run")
        lines.append(f"| {text(row.name, 80)} | {result} | {text(row.detail)} |")
    lines.append("")
    lines += requirement_lines(artifact)
    lines.append("")
    if passed:
        lines.append("A tsLAN maintainer reviews the pull request next.")
    else:
        lines.append("Fix what failed and push to this pull request; the check runs again.")
    lines.append(f"The whole output is in the [workflow run]({run_url}).")
    body = "\n".join(lines) + "\n"
    if len(body) > COMMENT_LIMIT:
        body = body[:COMMENT_LIMIT] + f"\n\nCut short; the whole output is in the [workflow run]({run_url}).\n"
    return body


def _listing_text(listing: str) -> str:
    """A listing's folder for the comment: as code when its names are
    valid, so it can hold nothing but letters, digits, hyphens and
    slashes, and escaped otherwise."""
    parts = listing.split("/")
    if len(parts) == 4 and parts[0] == listinglib.LISTINGS_FOLDER and all(
        listinglib.NAME_PATTERN.fullmatch(name) for name in parts[1:]
    ):
        return f"`{listing}`"
    return text(listing, 200)


class GitHub:
    """A small client for the GitHub REST API."""

    def __init__(self, token: str, api_url: str):
        self.token = token
        self.api_url = api_url.rstrip("/")

    def request(self, method: str, path: str, body: object = None, allow_missing: bool = False) -> object:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.api_url + path, data=data, method=method)
        request.add_header("Accept", "application/vnd.github+json")
        request.add_header("Authorization", f"Bearer {self.token}")
        request.add_header("X-GitHub-Api-Version", "2022-11-28")
        request.add_header("User-Agent", "tslan-cert-listings")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            if allow_missing and error.code == 404:
                return None
            raise ReportError(f"{method} {path}: HTTP {error.code}") from error
        except urllib.error.URLError as error:
            raise ReportError(f"{method} {path}: {error.reason}") from error
        return json.loads(payload) if payload else None

    def pages(self, path: str) -> list:
        items = []
        separator = "&" if "?" in path else "?"
        for page in range(1, 101):
            batch = self.request("GET", f"{path}{separator}per_page=100&page={page}")
            if not isinstance(batch, list):
                raise ReportError(f"GET {path}: not a list")
            items += batch
            if len(batch) < 100:
                break
        return items


def upsert_comment(api, repository: str, number: int, body: str) -> str:
    """Updates the comment this workflow posted before, or posts one."""
    for comment in api.pages(f"/repos/{repository}/issues/{number}/comments"):
        user = comment.get("user") or {}
        if user.get("login") == COMMENT_AUTHOR and str(comment.get("body", "")).startswith(MARKER):
            api.request("PATCH", f"/repos/{repository}/issues/comments/{int(comment['id'])}", {"body": body})
            return "updated"
    api.request("POST", f"/repos/{repository}/issues/{number}/comments", {"body": body})
    return "posted"


def set_labels(api, repository: str, number: int, passed: bool) -> None:
    add, remove = (PASSED_LABEL, FAILED_LABEL) if passed else (FAILED_LABEL, PASSED_LABEL)
    api.request("POST", f"/repos/{repository}/issues/{number}/labels", {"labels": [add]})
    api.request(
        "DELETE",
        f"/repos/{repository}/issues/{number}/labels/{urllib.parse.quote(remove)}",
        allow_missing=True,
    )


def report(artifact_folder: Path, environment: dict, api, dry_run: bool = False) -> str:
    """Reads the artifact, checks it against GitHub, and reports. Returns what it did."""
    repository = environment.get("GITHUB_REPOSITORY", "")
    head_sha = environment.get("HEAD_SHA", "")
    conclusion = environment.get("CONCLUSION", "")
    run_url = environment.get("RUN_URL", "")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise ReportError("GITHUB_REPOSITORY is not OWNER/NAME")
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head_sha):
        raise ReportError("HEAD_SHA is not a commit")
    if not run_url.startswith("https://"):
        raise ReportError("RUN_URL is not a link")

    artifact = read_artifact(artifact_folder)
    number = artifact.pr_number
    pull = api.request("GET", f"/repos/{repository}/pulls/{number}")
    if not isinstance(pull, dict) or pull.get("state") != "open":
        return f"pull request {number} is not open: nothing to report"
    if (pull.get("head") or {}).get("sha") != head_sha:
        return f"pull request {number}'s head is not the commit the check ran on: nothing to report"

    files = api.pages(f"/repos/{repository}/pulls/{number}/files")
    listing, trust_problems = check_pull_request_files(files)
    changed_files = pull.get("changed_files")
    if isinstance(changed_files, int) and changed_files != len(files):
        # GitHub lists at most 3000 files; any it leaves out are unchecked.
        trust_problems.append(f"GitHub lists {len(files)} of the {changed_files} files it changes")
    if listing is None and not trust_problems:
        return f"pull request {number} changes no listing: nothing to report"

    passed = has_passed(artifact, conclusion, trust_problems)
    rows = result_rows(artifact, trust_problems)
    body = render(artifact, listing or "(more than one)", passed, rows, head_sha, run_url)
    if dry_run:
        label = PASSED_LABEL if passed else FAILED_LABEL
        print(body)
        return f"would set the label `{label}` on pull request {number}"
    action = upsert_comment(api, repository, number, body)
    set_labels(api, repository, number, passed)
    return f"{action} the result on pull request {number}: {PASSED_LABEL if passed else FAILED_LABEL}"


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Posts the check's result on its pull request.")
    parser.add_argument("--artifact", type=Path, required=True, metavar="DIR")
    parser.add_argument("--dry-run", action="store_true", help="print instead of writing")
    options = parser.parse_args(arguments)
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if not token:
        print("GITHUB_TOKEN is not set", file=sys.stderr)
        return 1
    api = GitHub(token, os.environ.get("GITHUB_API_URL", "https://api.github.com"))
    try:
        print(report(options.artifact, dict(os.environ), api, options.dry_run))
    except ReportError as error:
        print(f"report-result: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
