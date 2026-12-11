#!/usr/bin/env python3
"""Builds the listing site from the listings folder.

    tools/build-site.py [--listings DIR] [--out DIR] [--commit SHA] [--repository OWNER/NAME]

Writes, in OUT (default `site`):

- `index.html`, a table of the listed devices;
- a page for each listing, `listings/<vendor>/<device>/<firmware>/index.html`,
  with its results and, beside it, a copy of its bundle and its
  submission.toml and status.toml;
- `listings.json`, the same data for anyone who wants it.

A listing without status.toml has been submitted but is not listed yet,
so the site leaves it out. A withdrawn or superseded listing stays on
the site, marked. A listing with a problem stops the build, so the site
never drops one silently. The output is the same for the same input.

Python 3.11 standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

import listinglib  # noqa: E402

#: The file in OUT that marks it as made by this tool, so that a rebuild
#: may empty it. Upload of the site leaves dotfiles out.
MARKER = ".build-site"

#: The names the site gives the profile keys it knows; any other key is shown as it is.
PROFILE_NAMES = {
    "avb_core": "AVB Core",
    "avb_lite": "AVB Lite",
    "avb_wireless": "AVB Wireless",
    "audio_basic": "Basic Audio",
    "audio_extended": "Extended Audio",
    "video_basic": "Basic Video",
}

VERDICTS = ("PASS", "FAIL", "WARN", "INCONCLUSIVE", "NOT APPLICABLE", "DECLARED")

#: tslan.org, whose stylesheet, icons and navigation the site shares.
TSLAN = "https://tslan.org/"

#: The certification guide, in tslan-cert's documentation.
GUIDE = "https://github.com/tslan-org/cert-tool/blob/main/docs/guide.md#8-certify-a-device"

#: The links of tslan.org's navigation: (address, icon class, label).
NAVIGATION = (
    (TSLAN, "icon icon-tslan", "tsLAN"),
    (TSLAN + "profiles.html", "icon solid fa-clipboard-list", "Profiles"),
    (TSLAN + "tools.html", "icon solid fa-terminal", "CLI Tools"),
)

#: What the site adds to tslan.org's stylesheet, in its colors.
STYLE = """
caption { caption-side: top; text-align: left; color: #737aa2; font-size: 0.85em;
  text-transform: uppercase; letter-spacing: 2px; padding-bottom: 0.75em; }
table td { vertical-align: top; }
.table-wrapper { overflow-x: auto; margin-bottom: 2em; }
.table-wrapper table { margin-bottom: 0; }
tr.inactive td, .muted { color: #737aa2; }
table.results td:first-child { white-space: nowrap; }
td.hash { word-break: break-all; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: 0.35em 1.5em; margin-bottom: 2em; }
dt { font-weight: 600; color: #c0caf5; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.85em; color: #c0caf5; }
.notice { text-align: left; background: #1f2335; border-left: solid 0.3em #f7768e; padding: 0.75em 1em; }
.verdict-pass { color: #9ece6a; }
.verdict-fail { color: #f7768e; font-weight: 600; }
.verdict-warn, .verdict-inconclusive { color: #e0af68; }
#footer small { color: #737aa2; }
@media screen and (max-width: 980px) { #nav { display: block; } }
@media screen and (max-width: 736px) {
  #nav { top: 1.5em; }
  #nav > ul > li { padding-right: 0.75em; }
  #nav > ul > li > a > span { display: none; }
  #nav > ul > li > a:before { margin-right: 0; }
  dl { grid-template-columns: 1fr; gap: 0 0; }
  dd { margin-bottom: 0.75em; }
}
""".strip()

#: The path of Material Symbols' "verified" icon, filled (Apache License 2.0).
VERIFIED_ICON = (
    "m344-60-76-128-144-32 14-148-98-112 98-112-14-148 144-32 76-128 136 58 136-58 76 128 144 32-14 148 "
    "98 112-98 112 14 148-144 32-76 128-136-58-136 58Zm94-278 226-226-56-58-170 170-86-84-56 56 142 142Z"
)


def icon_url(color: str) -> str:
    """The verified icon in `color`, as a CSS url()."""
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -960 960 960">'
        f'<path fill="{color}" d="{VERIFIED_ICON}"/></svg>'
    )
    return f'url("data:image/svg+xml,{quote(svg)}")'


def badge_style(selector: str, back: str, color: str) -> str:
    """A navigation badge with the verified icon, as tslan.org draws its own badge."""
    return f"{selector} {{ content: '\\00a0'; background: {back} {icon_url(color)} center / 62% no-repeat; }}"


#: The site's navigation badge, and the same badge under the pointer.
BADGE_STYLE = "\n".join(
    (
        badge_style("#nav > ul > li > a.icon-verified:before", "#414868", "#c0caf5"),
        badge_style("#nav > ul > li:hover > a.icon-verified:before", "#7aa2f7", "#ffffff"),
    )
)


class SiteError(Exception):
    """A listing the site cannot be built from."""


@dataclass
class Listing:
    """One listing, read from its folder."""

    folder: Path
    names: tuple[str, str, str]
    submission: dict
    status: dict
    manifest: dict
    results: list[dict]
    files: list[str] = field(default_factory=list)

    @property
    def path(self) -> str:
        """The listing's folder from the repository's root."""
        return "/".join((listinglib.LISTINGS_FOLDER, *self.names))

    @property
    def page(self) -> str:
        """The listing's page from the site's root."""
        return self.path + "/"

    @property
    def state(self) -> str:
        return self.status["state"]

    @property
    def since(self) -> str:
        return listinglib.since_text(self.status["since"]) or ""

    def sort_key(self) -> tuple:
        return (
            self.submission["vendor"].casefold(),
            self.submission["device"].casefold(),
            natural_key(self.submission["firmware"]),
        )


def natural_key(text: str) -> tuple:
    """Sorts "1.10" after "1.9"."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in re.split(r"(\d+)", text)
        if part
    )


def find_listings(root: Path) -> list[Path]:
    """Every folder three levels down from `root`, in order."""
    folders = []
    for vendor in sorted(root.iterdir()):
        if not vendor.is_dir() or vendor.name.startswith("."):
            continue
        for device in sorted(vendor.iterdir()):
            if not device.is_dir() or device.name.startswith("."):
                continue
            folders.extend(
                firmware
                for firmware in sorted(device.iterdir())
                if firmware.is_dir() and not firmware.name.startswith(".")
            )
    return folders


def read_listing(folder: Path) -> Listing:
    """Reads a listed folder, raising SiteError on any problem."""
    problems = listinglib.check_listing(folder)
    submission, _ = listinglib.read_toml(folder / "submission.toml")
    status, _ = listinglib.read_toml(folder / "status.toml")
    manifest, _ = listinglib.read_json(folder / "manifest.json")
    results_file, read_problems = listinglib.read_json(folder / "results.json")
    problems += read_problems
    results = results_file.get("results") if isinstance(results_file, dict) else None
    if results_file is not None and not _results_are_valid(results):
        problems.append("results.json must hold `results`, each with test, requirement, verdict and summary")
    files = []
    if isinstance(manifest, dict):
        files, file_problems = _bundle_files(folder, manifest)
        problems += file_problems
    if problems:
        raise SiteError("\n".join(f"{folder}: {problem}" for problem in problems))
    return Listing(
        folder=folder,
        names=(folder.parent.parent.name, folder.parent.name, folder.name),
        submission=submission,
        status=status,
        manifest=manifest,
        results=results,
        files=files,
    )


def _results_are_valid(results: object) -> bool:
    if not isinstance(results, list):
        return False
    keys = ("test", "requirement", "verdict", "summary")
    return all(
        isinstance(result, dict) and all(isinstance(result.get(key), str) for key in keys)
        for result in results
    )


def _bundle_files(folder: Path, manifest: dict) -> tuple[list[str], list[str]]:
    """The files the site copies: the bundle's, as its manifest lists
    them, then manifest.json, submission.toml and status.toml."""
    listed = manifest.get("files")
    if not isinstance(listed, dict):
        return [], ["manifest.json has no `files`"]
    problems = []
    files = []
    for name in sorted(listed):
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or not listinglib.is_allowed_file(name):
            problems.append(f"manifest.json lists `{name}`, which is not a file a bundle holds")
        elif not (folder / relative).is_file() or (folder / relative).is_symlink():
            problems.append(f"manifest.json lists `{name}`, which is missing")
        else:
            files.append(name)
    return files + ["manifest.json", "submission.toml", "status.toml"], problems


def prepare_output(out: Path) -> None:
    """Empties OUT if this tool made it; refuses any other folder that is not empty."""
    if out.exists():
        if (out / MARKER).is_file():
            shutil.rmtree(out)
        elif not out.is_dir() or any(out.iterdir()):
            raise SiteError(f"{out} exists and was not made by build-site.py; remove it or choose another")
    out.mkdir(parents=True, exist_ok=True)
    (out / MARKER).write_text("Made by tools/build-site.py; a rebuild empties this folder.\n", encoding="utf-8")


def escape(value: object) -> str:
    return html.escape(str(value), quote=True)


def escape_with_code(value: object) -> str:
    """Escapes text that marks code with backticks, as the profiles'
    requirement texts do, and shows that code as code."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", escape(value))


def profile_text(profile: dict) -> str:
    key = profile["key"]
    return f"{PROFILE_NAMES.get(key, key)} {profile['version']}"


def profiles_text(listing: Listing) -> str:
    return ", ".join(profile_text(profile) for profile in listing.submission["profiles"])


def brand(text: str) -> str:
    """Keeps the lowercase "ts" of "tsLAN" in text tslan.org's style uppercases."""
    return text.replace("tsLAN", '<span class="brand">tsLAN</span>')


def navigation_html(home: str) -> str:
    """tslan.org's navigation, with the site's own link last."""
    links = [*NAVIGATION, (home, "icon icon-verified", "Certified")]
    return "\n".join(
        f'<li><a class="{icon}" href="{address}" aria-label="{escape(label)}">'
        f"<span>{brand(escape(label))}</span></a></li>"
        for address, icon, label in links
    )


def table_html(table: str) -> str:
    """A table that scrolls sideways on a narrow screen."""
    return f'<div class="table-wrapper">\n{table}\n</div>'


def page(title: str, home: str, body: str, footer: str) -> str:
    """A whole page, in tslan.org's layout and stylesheet."""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="{TSLAN}assets/css/main.css">
<link rel="icon" type="image/png" href="{TSLAN}images/tsLAN%20Logo%20(1).png">
<link rel="apple-touch-icon" href="{TSLAN}images/tsLAN%20Logo%20(1).png">
<style>
{STYLE}
{BADGE_STYLE}
</style>
</head>
<body class="no-sidebar">
<div id="page-wrapper">
<section id="header">
<div class="container">
<h1 id="logo"><a href="{home}">Certified Devices</a></h1>
<p>Devices certified to the {brand("tsLAN")} profiles</p>
<nav id="nav">
<ul>
{navigation_html(home)}
</ul>
</nav>
</div>
</section>
<section id="main">
<div class="container">
<div id="content">
<article class="box post">
{body}
</article>
</div>
</div>
</section>
<section id="footer">
<div class="container">
<small>{footer}</small>
</div>
</section>
</div>
</body>
</html>
"""


def footer_html(repository: str, commit: str | None) -> str:
    source = f'<a href="https://github.com/{escape(repository)}">{escape(repository)}</a>'
    if commit:
        source = (
            f'<a href="https://github.com/{escape(repository)}/commit/{escape(commit)}">'
            f"{escape(repository)} at {escape(commit[:12])}</a>"
        )
    return (
        f"Built from {source}. Each listing rests on the bundle beside it, from a run of "
        '<a href="https://github.com/tslan-org/cert-tool">tslan-cert</a>, which anyone can check.'
    )


def state_html(listing: Listing, link_prefix: str) -> str:
    """The state of a listing, in words: what the table and the page show."""
    state = listing.state
    reason = listing.status.get("reason", "").strip()
    if state == "listed":
        return "Listed"
    if state == "withdrawn":
        text = "<strong>Withdrawn</strong>"
        return f"{text}: {escape(reason)}" if reason else text
    superseded_by = listing.status.get("superseded_by", "")
    target = f"{link_prefix}{quote(listinglib.folder_name(superseded_by))}/"
    text = f'<strong>Superseded</strong> by <a href="{target}">{escape(superseded_by)}</a>'
    return f"{text}: {escape(reason)}" if reason else text


def index_html(listings: list[Listing], repository: str, commit: str | None) -> str:
    rows = []
    for listing in listings:
        row_class = "inactive" if listing.state != "listed" else "active"
        rows.append(
            f'<tr class="{row_class}">'
            f"<td>{escape(listing.submission['vendor'])}</td>"
            f'<td><a href="{quote(listing.page)}">{escape(listing.submission["device"])}</a></td>'
            f"<td>{escape(listing.submission['firmware'])}</td>"
            f"<td>{escape(profiles_text(listing))}</td>"
            f"<td>{state_html(listing, quote(listing.path.rsplit('/', 1)[0]) + '/')}</td>"
            f"<td>{escape(listing.since)}</td>"
            "</tr>"
        )
    if rows:
        listed = sum(1 for listing in listings if listing.state == "listed")
        caption = f"{listed} listed"
        if len(listings) > listed:
            caption += f", {len(listings) - listed} withdrawn or superseded"
        table = table_html(
            "<table>\n"
            f"<caption>{escape(caption)}</caption>\n"
            "<thead><tr>"
            '<th scope="col">Vendor</th><th scope="col">Device</th><th scope="col">Firmware</th>'
            '<th scope="col">Profiles</th><th scope="col">State</th><th scope="col">Since</th>'
            "</tr></thead>\n<tbody>\n" + "\n".join(rows) + "\n</tbody>\n</table>"
        )
    else:
        table = (
            "<p>Certification submissions are not open yet. "
            "They open once the tsLAN profiles are ratified.</p>"
        )
    body = f"""<h3>Open self-certification</h3>
<p>tsLAN certification is open to any vendor, and vendors certify their own devices.
A vendor runs tslan-cert, the conformance test tool, on the device and submits the bundle
the run writes as a pull request to <a href="https://github.com/{escape(repository)}">{escape(repository)}</a>.
A workflow checks the bundle, and a tsLAN maintainer reviews what a workflow cannot,
such as that the submitter speaks for the vendor. Merging the pull request lists the device here.</p>
<p>Every tool the process needs is free and open source, under the MIT License:
the <a href="https://github.com/tslan-org/profiles">tsLAN profiles</a> that set the requirements,
<a href="https://github.com/tslan-org/cert-tool">tslan-cert</a>, which tests a device against them,
and the checks that run on each submission.
The <a href="{GUIDE}">certification guide</a> walks through a run.
Anyone can run the same tests on a unit they own and check a listing's evidence.</p>
<h3>Certified devices</h3>
<p>Each listing keeps the evidence it rests on: the bundle from a run of tslan-cert,
with its report, results and captures. A withdrawn listing stays here, marked, with the reason.
The same data is in <a href="listings.json">listings.json</a>.</p>
{table}"""
    return page("tsLAN certified devices", "./", body, footer_html(repository, commit))


def listing_html(listing: Listing, repository: str, commit: str | None) -> str:
    submission = listing.submission
    manifest = listing.manifest
    dut = manifest.get("dut") if isinstance(manifest.get("dut"), dict) else {}
    title = f"{submission['vendor']} {submission['device']}, firmware {submission['firmware']}"

    notice = ""
    if listing.state != "listed":
        notice = f'<p class="notice">{state_html(listing, "../")} (since {escape(listing.since)})</p>\n'

    details = [
        ("Vendor", escape(submission["vendor"])),
        ("Device", escape(submission["device"])),
        ("Firmware", escape(submission["firmware"])),
        ("State", f"{state_html(listing, '../')}, since {escape(listing.since)}"),
        ("Profiles", escape(profiles_text(listing))),
        ("Roles", escape(", ".join(submission["roles"]))),
    ]
    if submission.get("lab", "").strip():
        details.append(("Lab", escape(submission["lab"])))
    contact = submission["contact"]
    details.append(("Contact", f'<a href="mailto:{escape(quote(contact, safe="@.+-_"))}">{escape(contact)}</a>'))
    tool = f"{manifest.get('tool', 'tslan-cert')} {manifest.get('tool_version', '')}".strip()
    created = manifest.get("created")
    details.append(("Tested with", escape(f"{tool}, on {created}" if created else tool)))
    entity = ", ".join(str(dut[key]) for key in ("entity_name", "entity_id") if dut.get(key))
    if entity:
        details.append(("Entity", escape(entity)))
    if dut.get("description"):
        details.append(("Setup", escape(dut["description"])))
    detail_html = "\n".join(f"<dt>{name}</dt><dd>{value}</dd>" for name, value in details)

    result_rows = []
    for result in listing.results:
        verdict = result["verdict"]
        verdict_class = "verdict-" + re.sub(r"[^a-z]+", "-", verdict.lower()).strip("-")
        requirement = escape(result["requirement"])
        if isinstance(result.get("reference"), str) and result["reference"]:
            requirement += f" ({escape(result['reference'])})"
        if isinstance(result.get("requirement_text"), str) and result["requirement_text"]:
            requirement += f'<br><span class="muted">{escape_with_code(result["requirement_text"])}</span>'
        result_rows.append(
            "<tr>"
            f"<td>{escape(result['test'])}</td>"
            f"<td>{requirement}</td>"
            f'<td class="{verdict_class}">{escape(verdict)}</td>'
            f"<td>{escape_with_code(result['summary'])}</td>"
            "</tr>"
        )
    results_table = table_html(
        '<table class="results">\n'
        f"<caption>{escape(results_caption(listing.results))}</caption>\n"
        '<thead><tr><th scope="col">Test</th><th scope="col">Requirement</th>'
        '<th scope="col">Verdict</th><th scope="col">Summary</th></tr></thead>\n'
        "<tbody>\n" + "\n".join(result_rows) + "\n</tbody>\n</table>"
    )

    file_rows = []
    for name in listing.files:
        data = (listing.folder / name).read_bytes()
        file_rows.append(
            "<tr>"
            f'<td><a href="{quote(name)}">{escape(name)}</a></td>'
            f"<td>{len(data):,} bytes</td>"
            f'<td class="hash"><code>{hashlib.sha256(data).hexdigest()}</code></td>'
            "</tr>"
        )
    files_table = table_html(
        "<table>\n<caption>Files</caption>\n"
        '<thead><tr><th scope="col">File</th><th scope="col">Size</th><th scope="col">SHA-256</th></tr></thead>\n'
        "<tbody>\n" + "\n".join(file_rows) + "\n</tbody>\n</table>"
    )

    body = f"""<h2>{brand(escape(title))}</h2>
{notice}<dl>
{detail_html}
</dl>
<p><a href="report.html">The full report</a> of the run, with the evidence for each result.</p>
<h3>Results</h3>
{results_table}
<h3>Bundle</h3>
<p>The bundle from the run, with the vendor's submission.toml and the listing's status.toml.
They are also in the repository, at <code>{escape(listing.path)}</code>, where
<code>tslan-cert verify</code> checks them.</p>
{files_table}"""
    return page(title, "../../../../", body, footer_html(repository, commit))


def results_caption(results: list[dict]) -> str:
    counts = [
        f"{count} {verdict}"
        for verdict in VERDICTS
        if (count := sum(1 for result in results if result["verdict"] == verdict))
    ]
    others = sum(1 for result in results if result["verdict"] not in VERDICTS)
    if others:
        counts.append(f"{others} other")
    total = f"{len(results)} {'test' if len(results) == 1 else 'tests'}"
    return f"{total}: {', '.join(counts)}" if counts else total


def listing_data(listing: Listing) -> dict:
    """A listing's entry in listings.json."""
    submission = listing.submission
    manifest = listing.manifest
    dut = manifest.get("dut") if isinstance(manifest.get("dut"), dict) else {}
    counts = {}
    for result in listing.results:
        counts[result["verdict"]] = counts.get(result["verdict"], 0) + 1
    return {
        "vendor": submission["vendor"],
        "device": submission["device"],
        "firmware": submission["firmware"],
        "path": listing.path,
        "page": listing.page,
        "report": listing.page + "report.html",
        "state": listing.state,
        "since": listing.since,
        "reason": listing.status.get("reason", ""),
        "superseded_by": listing.status.get("superseded_by", ""),
        "profiles": [
            {"key": profile["key"], "version": profile["version"]} for profile in submission["profiles"]
        ],
        "roles": list(submission["roles"]),
        "lab": submission.get("lab", ""),
        "contact": submission["contact"],
        "tool": manifest.get("tool"),
        "tool_version": manifest.get("tool_version"),
        "tested": manifest.get("created"),
        "entity_id": dut.get("entity_id"),
        "entity_name": dut.get("entity_name"),
        "verdicts": dict(sorted(counts.items())),
        "files": [listing.page + name for name in listing.files],
    }


def build(listings_root: Path, out: Path, repository: str, commit: str | None) -> list[Listing]:
    """Builds the site; returns the listings it put on it."""
    listings = []
    problems = []
    if listings_root.is_dir():
        for folder in find_listings(listings_root):
            if not (folder / "status.toml").exists():
                print(f"{folder}: submitted, not listed yet; left out")
                continue
            try:
                listings.append(read_listing(folder))
            except SiteError as error:
                problems.append(str(error))
    if problems:
        raise SiteError("\n".join(problems))
    listings.sort(key=Listing.sort_key)

    prepare_output(out)
    for listing in listings:
        destination = out.joinpath(*listing.path.split("/"))
        for name in listing.files:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(listing.folder / name, target)
        (destination / "index.html").write_text(listing_html(listing, repository, commit), encoding="utf-8")
    (out / "index.html").write_text(index_html(listings, repository, commit), encoding="utf-8")
    data = {"format": 1, "listings": [listing_data(listing) for listing in listings]}
    (out / "listings.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return listings


def main(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Builds the listing site.")
    parser.add_argument("--listings", type=Path, default=Path(listinglib.LISTINGS_FOLDER), metavar="DIR")
    parser.add_argument("--out", type=Path, default=Path("site"), metavar="DIR")
    parser.add_argument("--commit", help="the commit the site is built from, for its footer")
    parser.add_argument("--repository", default="tslan-org/cert", metavar="OWNER/NAME")
    options = parser.parse_args(arguments)
    if options.commit and not re.fullmatch(r"[0-9a-f]{7,64}", options.commit):
        parser.error("--commit must be a commit's hexadecimal name")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", options.repository):
        parser.error("--repository must be OWNER/NAME")
    try:
        listings = build(options.listings, options.out, options.repository, options.commit)
    except SiteError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"Built {options.out}: {len(listings)} {'listing' if len(listings) == 1 else 'listings'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
