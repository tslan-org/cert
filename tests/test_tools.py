"""Tests for the tools in tools/, run on the example listing in
tests/fixtures/listings.

    python3 -m unittest discover -s tests -v

Python 3.11 standard library only.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
FIXTURE_LISTINGS = ROOT / "tests" / "fixtures" / "listings"
FIXTURE = FIXTURE_LISTINGS / "example-audio" / "studio-mic" / "1-2-3"
LISTING_PATH = "listings/example-audio/studio-mic/1-2-3"


def load_tool(name: str):
    """Imports tools/NAME.py as a module."""
    if str(TOOLS) not in sys.path:
        sys.path.insert(0, str(TOOLS))
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


listinglib = load_tool("listinglib")
check_changes = load_tool("check-changes")
report_result = load_tool("report-result")


def run_tool(name: str, *arguments: object, cwd: Path | None = None) -> subprocess.CompletedProcess:
    """Runs tools/NAME.py as the workflows do."""
    return subprocess.run(
        [sys.executable, str(TOOLS / f"{name}.py"), *map(str, arguments)],
        capture_output=True,
        text=True,
        cwd=cwd,
        check=False,
    )


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TemporaryListings(unittest.TestCase):
    """A test with its own copy of the fixture's listings folder."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.listings = self.directory / "listings"
        shutil.copytree(FIXTURE_LISTINGS, self.listings)
        self.listing = self.listings / "example-audio" / "studio-mic" / "1-2-3"

    def write(self, path: Path, text: str) -> None:
        path.write_text(text, encoding="utf-8")

    def edit(self, path: Path, old: str, new: str) -> None:
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")

    def add_firmware(self, firmware: str) -> Path:
        """A second listing of the same device, at another firmware version."""
        folder = self.listing.parent / listinglib.folder_name(firmware)
        shutil.copytree(self.listing, folder)
        self.edit(folder / "submission.toml", 'firmware = "1.2.3"', f'firmware = "{firmware}"')
        self.edit(folder / "manifest.json", '"firmware": "1.2.3"', f'"firmware": "{firmware}"')
        return folder


class FixtureTest(unittest.TestCase):
    def test_manifest_hashes_are_right(self):
        manifest = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["format"], 1)
        for name, digest in manifest["files"].items():
            with self.subTest(name=name):
                self.assertEqual(digest, "sha256:" + sha256(FIXTURE / name))

    def test_every_bundle_file_is_listed(self):
        manifest = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
        present = {
            path.relative_to(FIXTURE).as_posix() for path in FIXTURE.rglob("*") if path.is_file()
        }
        self.assertEqual(present - {"manifest.json", "submission.toml", "status.toml"}, set(manifest["files"]))

    def test_is_marked_as_an_example(self):
        manifest = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("Example only", manifest["dut"]["description"])
        for name in ("submission.toml", "status.toml", "pics.toml", "report.html", "junit.xml"):
            self.assertIn("Example only", (FIXTURE / name).read_text(encoding="utf-8"), name)

    def test_is_not_in_the_real_listings(self):
        real = ROOT / "listings"
        self.assertEqual(sorted(path.name for path in real.iterdir()), ["README.md"])

    def test_captures_are_pcapng(self):
        for capture in (FIXTURE / "captures").iterdir():
            self.assertEqual(capture.read_bytes()[:4], b"\x0a\x0d\x0d\x0a", capture.name)


class FolderNameTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(listinglib.folder_name("Example Audio"), "example-audio")
        self.assertEqual(listinglib.folder_name("Studio Mic"), "studio-mic")
        self.assertEqual(listinglib.folder_name("1.2.3"), "1-2-3")
        self.assertEqual(listinglib.folder_name("Müller Tontechnik GmbH"), "muller-tontechnik-gmbh")
        self.assertEqual(listinglib.folder_name("  v2.0 (beta)  "), "v2-0-beta")
        self.assertEqual(listinglib.folder_name("--"), "")

    def test_allowed_files(self):
        for name in ("manifest.json", "results.json", "report.html", "junit.xml", "pics.toml",
                     "submission.toml", "status.toml", "captures/CORE-04.1.pcapng",
                     "wireless/air.pcapng", "wireless/air.pcap", "wireless/wired.pcap"):
            self.assertTrue(listinglib.is_allowed_file(name), name)
        for name in ("README.md", "index.html", "captures/a/b.pcapng", "captures/x.pcap",
                     "captures/.hidden.pcapng", "other/CORE-04.1.pcapng", "",
                     "wireless/other.pcapng", "wireless/air.json", "wireless/a/air.pcap"):
            self.assertFalse(listinglib.is_allowed_file(name), name)


class ValidateSubmissionTest(TemporaryListings):
    def problems(self) -> list[str]:
        return listinglib.check_listing(self.listing)

    def assertProblem(self, fragment: str) -> None:
        problems = self.problems()
        self.assertTrue(
            any(fragment in problem for problem in problems),
            f"no problem mentions {fragment!r}: {problems}",
        )

    def test_fixture_passes(self):
        result = run_tool("validate-submission", FIXTURE)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(": ok", result.stdout)

    def test_json_and_markdown(self):
        output = self.directory / "submission.json"
        result = run_tool("validate-submission", self.listing, "--json", output, "--markdown")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), {"passed": True, "problems": []})
        self.assertIn("no problems", result.stdout)

    def test_single_files(self):
        result = run_tool("validate-submission", FIXTURE / "submission.toml", FIXTURE / "status.toml")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_reports_problems_and_exits_1(self):
        self.edit(self.listing / "submission.toml", 'contact = "certification@example.com"\n', "")
        output = self.directory / "submission.json"
        result = run_tool("validate-submission", self.listing, "--json", output)
        self.assertEqual(result.returncode, 1)
        self.assertIn("`contact` is missing", result.stdout)
        self.assertFalse(json.loads(output.read_text(encoding="utf-8"))["passed"])

    def test_unknown_path_exits_2(self):
        result = run_tool("validate-submission", FIXTURE / "manifest.json")
        self.assertEqual(result.returncode, 2)

    def test_status_may_be_missing(self):
        (self.listing / "status.toml").unlink()
        self.assertEqual(self.problems(), [])

    def test_submission_must_be_there(self):
        (self.listing / "submission.toml").unlink()
        self.assertProblem("submission.toml is missing")

    def test_unreadable_toml(self):
        self.write(self.listing / "submission.toml", 'vendor = "Example Audio\n')
        self.assertProblem("submission.toml could not be read")

    def test_unknown_field(self):
        self.edit(self.listing / "submission.toml", 'lab = ""', 'lab = ""\ncolour = "red"')
        self.assertProblem("unknown field `colour`")

    def test_contact_must_be_an_email_address(self):
        self.edit(self.listing / "submission.toml", "certification@example.com", "call us")
        self.assertProblem("`contact` must be an email address")

    def test_profiles(self):
        self.edit(self.listing / "submission.toml", 'profiles = [ { key = "avb_core", version = "0.9-draft" } ]',
                  "profiles = []")
        self.assertProblem("`profiles` must list at least one profile")

    def test_duplicate_profile(self):
        self.edit(
            self.listing / "submission.toml",
            'profiles = [ { key = "avb_core", version = "0.9-draft" } ]',
            'profiles = [ { key = "avb_core", version = "0.9-draft" }, { key = "avb_core", version = "1.0" } ]',
        )
        self.assertProblem("`avb_core` is listed twice")

    def test_roles(self):
        self.edit(self.listing / "submission.toml", 'roles = ["talker"]', 'roles = ["talker", "talker", "Listener"]')
        self.assertProblem("role `talker` is listed twice")
        self.assertProblem("role 'Listener' must be a lowercase name")

    def test_state(self):
        self.edit(self.listing / "status.toml", 'state = "listed"', 'state = "pending"')
        self.assertProblem("`state` must be one of listed, withdrawn, superseded")

    def test_since(self):
        self.edit(self.listing / "status.toml", 'since = "2026-12-09"', 'since = "9 December"')
        self.assertProblem("`since` must be a date")

    def test_since_may_be_a_toml_date(self):
        self.edit(self.listing / "status.toml", 'since = "2026-12-09"', "since = 2026-12-09")
        self.assertEqual(self.problems(), [])

    def test_withdrawn_needs_a_reason(self):
        self.edit(self.listing / "status.toml", 'state = "listed"', 'state = "withdrawn"')
        self.assertProblem("a withdrawn listing needs a `reason`")

    def test_superseded_needs_its_successor(self):
        self.edit(self.listing / "status.toml", 'state = "listed"', 'state = "superseded"')
        self.edit(self.listing / "status.toml", 'reason = ""', 'reason = "a newer firmware is listed"')
        self.assertProblem("a superseded listing needs `superseded_by`")
        self.edit(self.listing / "status.toml", 'superseded_by = ""', 'superseded_by = "1.2.4"')
        self.assertProblem("firmware '1.2.4' has no listing at `1-2-4`")
        self.add_firmware("1.2.4")
        self.assertEqual(self.problems(), [])

    def test_superseded_by_only_when_superseded(self):
        self.edit(self.listing / "status.toml", 'superseded_by = ""', 'superseded_by = "1.2.4"')
        self.assertProblem("`superseded_by` is only for a superseded listing")

    def test_folder_names_follow_the_submission(self):
        moved = self.listing.parent / "1-2-4"
        self.listing.rename(moved)
        self.listing = moved
        self.assertProblem("the firmware folder is `1-2-4`, but submission.toml's firmware '1.2.3' gives `1-2-3`")

    def test_folder_names_are_lowercase(self):
        moved = self.listings / "Example-Audio"
        (self.listings / "example-audio").rename(moved)
        self.listing = moved / "studio-mic" / "1-2-3"
        self.assertProblem("folder `Example-Audio` must be lowercase")

    def test_firmware_matches_the_run(self):
        self.edit(self.listing / "manifest.json", '"firmware": "1.2.3"', '"firmware": "1.2.2"')
        self.assertProblem("the device reported '1.2.2' in the run")

    def test_unreported_firmware_is_not_a_problem(self):
        self.edit(self.listing / "manifest.json", '"firmware": "1.2.3"', '"firmware": null')
        self.assertEqual(self.problems(), [])

    def test_profiles_match_the_run(self):
        self.edit(self.listing / "manifest.json", '"version": "0.9-draft"', '"version": "1.0"')
        self.assertProblem("submission.toml's profiles are not the ones the run tested")


class BuildSiteTest(TemporaryListings):
    def build(self, out: Path | None = None, *extra: str) -> subprocess.CompletedProcess:
        out = out or self.directory / "site"
        return run_tool("build-site", "--listings", self.listings, "--out", out, *extra)

    def built(self, out: Path | None = None) -> Path:
        out = out or self.directory / "site"
        result = self.build(out, "--commit", "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return out

    def test_builds_the_fixture(self):
        result = run_tool("build-site", "--listings", FIXTURE_LISTINGS, "--out", self.directory / "site")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("1 listing", result.stdout)

    def test_index(self):
        site = self.built()
        index = (site / "index.html").read_text(encoding="utf-8")
        self.assertTrue(index.startswith("<!DOCTYPE html>"))
        self.assertIn('<html lang="en">', index)
        for text in ("Example Audio", f'href="{LISTING_PATH}/"', ">Studio Mic</a>", "1.2.3",
                     "AVB Core 0.9-draft", "Listed", "2026-12-09", 'href="listings.json"',
                     '<th scope="col">Vendor</th>', "0123456789ab", "Open self-certification",
                     'href="https://github.com/tslan-org/cert-tool"'):
            self.assertIn(text, index)
        self.assertNotIn("<script", index)

    def test_listing_page(self):
        site = self.built()
        page = (site / LISTING_PATH / "index.html").read_text(encoding="utf-8")
        for test in ("CORE-01.1", "CORE-03.1", "CORE-04.1", "CORE-05.1", "CORE-06.1"):
            self.assertIn(f"<td>{test}</td>", page)
        self.assertEqual(page.count('class="verdict-pass">PASS</td>'), 5)
        self.assertIn("5 tests: 5 PASS", page)
        self.assertIn("Sends <code>Pdelay_Resp</code> within 15 ms", page)
        self.assertIn('href="report.html"', page)
        self.assertIn('href="captures/CORE-04.1.pcapng"', page)
        self.assertIn('href="submission.toml"', page)
        self.assertIn("mailto:certification@example.com", page)
        self.assertIn("tslan-cert 0.1.0", page)
        self.assertIn('href="../../../../"', page)
        self.assertIn(sha256(FIXTURE / "results.json"), page)
        self.assertNotIn("<script", page)

    def test_pages_share_the_design_of_tslan_org(self):
        site = self.built()
        for page in (site / "index.html", site / LISTING_PATH / "index.html"):
            text = page.read_text(encoding="utf-8")
            self.assertIn('<link rel="stylesheet" href="https://tslan.org/assets/css/main.css">', text)
            self.assertIn('<section id="header">', text)
            self.assertIn('href="https://tslan.org/profiles.html"', text)
            self.assertIn('<span class="brand">tsLAN</span>', text)
            self.assertIn('<a class="icon icon-verified" href=', text)

    def test_bundle_is_copied_unchanged(self):
        site = self.built()
        manifest = json.loads((FIXTURE / "manifest.json").read_text(encoding="utf-8"))
        for name in [*manifest["files"], "manifest.json", "submission.toml", "status.toml"]:
            self.assertEqual(sha256(site / LISTING_PATH / name), sha256(FIXTURE / name), name)

    def test_listings_json(self):
        site = self.built()
        data = json.loads((site / "listings.json").read_text(encoding="utf-8"))
        self.assertEqual(data["format"], 1)
        self.assertEqual(len(data["listings"]), 1)
        listing = data["listings"][0]
        self.assertEqual(listing["vendor"], "Example Audio")
        self.assertEqual(listing["device"], "Studio Mic")
        self.assertEqual(listing["firmware"], "1.2.3")
        self.assertEqual(listing["path"], LISTING_PATH)
        self.assertEqual(listing["page"], LISTING_PATH + "/")
        self.assertEqual(listing["report"], LISTING_PATH + "/report.html")
        self.assertEqual(listing["state"], "listed")
        self.assertEqual(listing["since"], "2026-12-09")
        self.assertEqual(listing["profiles"], [{"key": "avb_core", "version": "0.9-draft"}])
        self.assertEqual(listing["roles"], ["talker"])
        self.assertEqual(listing["tool_version"], "0.1.0")
        self.assertEqual(listing["verdicts"], {"PASS": 5})
        for file in listing["files"]:
            self.assertTrue((site / file).is_file(), file)

    def test_the_same_input_gives_the_same_site(self):
        first = self.built(self.directory / "first")
        second = self.built(self.directory / "second")
        first_files = sorted(path.relative_to(first) for path in first.rglob("*") if path.is_file())
        second_files = sorted(path.relative_to(second) for path in second.rglob("*") if path.is_file())
        self.assertEqual(first_files, second_files)
        for name in first_files:
            self.assertEqual((first / name).read_bytes(), (second / name).read_bytes(), name)

    def test_unlisted_listing_is_left_out(self):
        (self.listing / "status.toml").unlink()
        site = self.built()
        self.assertIn("Certification submissions are not open yet.", (site / "index.html").read_text(encoding="utf-8"))
        self.assertFalse((site / LISTING_PATH).exists())
        self.assertEqual(json.loads((site / "listings.json").read_text(encoding="utf-8"))["listings"], [])

    def test_empty_listings_folder(self):
        shutil.rmtree(self.listings)
        self.listings.mkdir()
        (self.listings / "README.md").write_text("# Listings\n", encoding="utf-8")
        site = self.built()
        self.assertIn("Certification submissions are not open yet.", (site / "index.html").read_text(encoding="utf-8"))

    def test_withdrawn_listing_is_marked(self):
        self.edit(self.listing / "status.toml", 'state = "listed"', 'state = "withdrawn"')
        self.edit(self.listing / "status.toml", 'reason = ""', 'reason = "CORE-04.1 fails on a re-test"')
        self.edit(self.listing / "status.toml", 'since = "2026-12-09"', 'since = "2026-12-20"')
        site = self.built()
        index = (site / "index.html").read_text(encoding="utf-8")
        self.assertIn('<tr class="inactive">', index)
        self.assertIn("<strong>Withdrawn</strong>: CORE-04.1 fails on a re-test", index)
        self.assertIn("2026-12-20", index)
        self.assertIn("0 listed, 1 withdrawn or superseded", index)
        page = (site / LISTING_PATH / "index.html").read_text(encoding="utf-8")
        self.assertIn('<p class="notice"><strong>Withdrawn</strong>', page)
        data = json.loads((site / "listings.json").read_text(encoding="utf-8"))
        self.assertEqual(data["listings"][0]["state"], "withdrawn")
        self.assertEqual(data["listings"][0]["reason"], "CORE-04.1 fails on a re-test")

    def test_superseded_listing_links_its_successor(self):
        newer = self.add_firmware("1.2.10")
        self.edit(self.listing / "status.toml", 'state = "listed"', 'state = "superseded"')
        self.edit(self.listing / "status.toml", 'reason = ""', 'reason = "1.2.10 is listed"')
        self.edit(self.listing / "status.toml", 'superseded_by = ""', 'superseded_by = "1.2.10"')
        site = self.built()
        index = (site / "index.html").read_text(encoding="utf-8")
        self.assertIn('Superseded</strong> by <a href="listings/example-audio/studio-mic/1-2-10/">1.2.10</a>', index)
        self.assertLess(index.index("<td>1.2.3</td>"), index.index("<td>1.2.10</td>"))
        page = (site / LISTING_PATH / "index.html").read_text(encoding="utf-8")
        self.assertIn('href="../1-2-10/"', page)
        self.assertTrue((site / "listings" / "example-audio" / "studio-mic" / newer.name / "index.html").is_file())

    def test_html_is_escaped(self):
        self.edit(self.listing / "submission.toml", 'vendor = "Example Audio"', 'vendor = "Example <Audio> & Co"')
        moved = self.listings / "example-audio-co"
        (self.listings / "example-audio").rename(moved)
        site = self.built()
        index = (site / "index.html").read_text(encoding="utf-8")
        self.assertIn("Example &lt;Audio&gt; &amp; Co", index)
        self.assertNotIn("<Audio>", index)

    def test_a_listing_with_a_problem_stops_the_build(self):
        self.edit(self.listing / "submission.toml", 'contact = "certification@example.com"\n', "")
        out = self.directory / "site"
        result = self.build(out)
        self.assertEqual(result.returncode, 1)
        self.assertIn("`contact` is missing", result.stderr)
        self.assertFalse(out.exists())

    def test_missing_bundle_file_stops_the_build(self):
        (self.listing / "captures" / "CORE-04.1.pcapng").unlink()
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("captures/CORE-04.1.pcapng`, which is missing", result.stderr)

    def test_manifest_cannot_reach_outside_the_listing(self):
        self.edit(self.listing / "manifest.json", '"pics.toml": ', '"../../../../../README.md": "sha256:00",\n    "pics.toml": ')
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not a file a bundle holds", result.stderr)

    def test_results_must_be_readable(self):
        self.write(self.listing / "results.json", '{"results": [{"test": "CORE-01.1"}]}')
        result = self.build()
        self.assertEqual(result.returncode, 1)
        self.assertIn("results.json must hold `results`", result.stderr)

    def test_rebuilds_its_own_output_but_no_other_folder(self):
        out = self.built()
        (out / "stale.html").write_text("old", encoding="utf-8")
        self.built(out)
        self.assertFalse((out / "stale.html").exists())
        other = self.directory / "other"
        other.mkdir()
        (other / "keep.txt").write_text("keep", encoding="utf-8")
        result = self.build(other)
        self.assertEqual(result.returncode, 1)
        self.assertTrue((other / "keep.txt").exists())


class CheckChangesTest(unittest.TestCase):
    Change = check_changes.Change

    def classify(self, changes, in_base=()):
        return check_changes.classify(changes, lambda listing: listing in in_base)

    def added(self, *names: str, listing: str = LISTING_PATH):
        return [self.Change("A", f"{listing}/{name}") for name in names]

    def test_no_listing_is_not_a_submission(self):
        outcome = self.classify([self.Change("M", "tools/build-site.py"), self.Change("M", "listings/README.md")])
        self.assertTrue(outcome.passed)
        self.assertIsNone(outcome.listing)

    def test_a_new_listing(self):
        outcome = self.classify(self.added("manifest.json", "results.json", "report.html", "junit.xml",
                                           "pics.toml", "captures/CORE-04.1.pcapng", "submission.toml"))
        self.assertEqual(outcome.problems, [])
        self.assertEqual(outcome.listing, LISTING_PATH)

    def test_files_a_listing_does_not_hold(self):
        outcome = self.classify(self.added("manifest.json", "README.md", "captures/deep/x.pcapng"))
        self.assertEqual(len(outcome.problems), 2)
        self.assertIn("README.md` is not a file a listing holds", outcome.problems[0])

    def test_one_listing_per_pull_request(self):
        outcome = self.classify(self.added("manifest.json") + self.added("manifest.json", listing="listings/example-audio/studio-mic/1-2-4"))
        self.assertIsNone(outcome.listing)
        self.assertIn("changes more than one listing", outcome.problems[0])

    def test_nothing_outside_the_listing(self):
        outcome = self.classify(self.added("manifest.json") + [self.Change("M", ".github/workflows/check.yml")])
        self.assertEqual(outcome.listing, LISTING_PATH)
        self.assertIn("changes `.github/workflows/check.yml`, outside the listing", outcome.problems[0])

    def test_a_listed_bundle_does_not_change(self):
        outcome = self.classify([self.Change("M", f"{LISTING_PATH}/results.json")], in_base={LISTING_PATH})
        self.assertIn("already in the repository", outcome.problems[0])
        outcome = self.classify(self.added("captures/CORE-07.1.pcapng"), in_base={LISTING_PATH})
        self.assertIn("already in the repository", outcome.problems[0])

    def test_status_of_a_listing_may_change(self):
        for status in ("A", "M"):
            outcome = self.classify([self.Change(status, f"{LISTING_PATH}/status.toml")], in_base={LISTING_PATH})
            self.assertEqual(outcome.problems, [], status)

    def test_a_listing_is_not_removed(self):
        outcome = self.classify([self.Change("D", f"{LISTING_PATH}/status.toml")], in_base={LISTING_PATH})
        self.assertIn("withdrawn in its status.toml, not removed", outcome.problems[0])

    def test_no_symbolic_links(self):
        outcome = self.classify([self.Change("A", f"{LISTING_PATH}/results.json", "120000")])
        self.assertIn("is a symbolic link", outcome.problems[0])

    def test_folder_names(self):
        outcome = self.classify(self.added("manifest.json", listing="listings/Example_Audio/studio-mic/1.2.3"))
        self.assertEqual(len(outcome.problems), 2)
        self.assertIn("folder `Example_Audio`", outcome.problems[0])
        self.assertIn("folder `1.2.3`", outcome.problems[1])

    def test_parse_raw_diff(self):
        output = (
            b":000000 100644 0000000 1111111 A\0listings/a/b/c/manifest.json\0"
            b":100644 000000 2222222 0000000 D\0tools/old.py\0"
            b":000000 120000 0000000 3333333 A\0listings/a/b/c/results.json\0"
        )
        self.assertEqual(
            check_changes.parse_raw_diff(output),
            [
                self.Change("A", "listings/a/b/c/manifest.json", "100644"),
                self.Change("D", "tools/old.py", "000000"),
                self.Change("A", "listings/a/b/c/results.json", "120000"),
            ],
        )
        self.assertEqual(check_changes.parse_raw_diff(b""), [])


@unittest.skipUnless(shutil.which("git"), "needs git")
class CheckChangesGitTest(unittest.TestCase):
    """check-changes.py on a real repository, as the check workflow runs it."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.repository = Path(temporary.name) / "repository"
        self.repository.mkdir()
        self.environment = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q", "-b", "main")
        (self.repository / "listings").mkdir()
        (self.repository / "listings" / "README.md").write_text("# Listings\n", encoding="utf-8")
        self.commit("base")

    def git(self, *arguments: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=Example", "-c", "user.email=example@example.com",
             "-c", "commit.gpgsign=false", *arguments],
            cwd=self.repository, env=self.environment, check=True, capture_output=True,
        )

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def check(self) -> tuple[subprocess.CompletedProcess, dict, str]:
        output = self.repository.parent / "output"
        output.write_text("", encoding="utf-8")
        result_file = self.repository.parent / "changes.json"
        result = run_tool("check-changes", "--base", "HEAD^1", "--head", "HEAD", "--json", result_file,
                          "--github-output", output, cwd=self.repository)
        return result, json.loads(result_file.read_text(encoding="utf-8")), output.read_text(encoding="utf-8")

    def test_new_listing_then_a_change_to_it(self):
        shutil.copytree(FIXTURE, self.repository / LISTING_PATH)
        self.commit("add the listing")
        result, data, output = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(data["passed"])
        self.assertEqual(data["listing"], LISTING_PATH)
        self.assertEqual(output, f"listing={LISTING_PATH}\n")

        (self.repository / LISTING_PATH / "results.json").write_text("{}", encoding="utf-8")
        (self.repository / LISTING_PATH / "status.toml").write_text('state = "withdrawn"\n', encoding="utf-8")
        self.commit("change it")
        result, data, output = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(len(data["problems"]), 1)
        self.assertIn("results.json` of a listing already in the repository", data["problems"][0])
        self.assertEqual(output, f"listing={LISTING_PATH}\n")

    def test_not_a_submission(self):
        (self.repository / "tools").mkdir()
        (self.repository / "tools" / "x.py").write_text("", encoding="utf-8")
        self.commit("a tool")
        result, data, output = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIsNone(data["listing"])
        self.assertEqual(output, "")

    def test_symbolic_link_is_refused(self):
        folder = self.repository / LISTING_PATH
        folder.mkdir(parents=True)
        (folder / "results.json").symlink_to("/etc/hostname")
        self.commit("a link")
        result, data, _ = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("is a symbolic link", data["problems"][0])


class FakeGitHub:
    """Stands in for the GitHub API: answers reads, records writes."""

    def __init__(self, pull=None, files=None, comments=None):
        self.pull = pull
        self.files = files or []
        self.comments = comments or []
        self.writes = []

    def request(self, method, path, body=None, allow_missing=False):
        if method == "GET":
            return self.pull
        self.writes.append((method, path, body))
        return {}

    def pages(self, path):
        return self.files if path.endswith("/files") else self.comments


HEAD_SHA = "a" * 40
ENVIRONMENT = {
    "GITHUB_REPOSITORY": "tslan-org/cert",
    "HEAD_SHA": HEAD_SHA,
    "CONCLUSION": "success",
    "RUN_URL": "https://github.com/tslan-org/cert/actions/runs/1",
}


class ReportResultTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.artifact = Path(temporary.name)
        self.write_artifact()

    def write_artifact(self, passed: bool = True, **overrides) -> None:
        files = {
            "pr-number": "7\n",
            "steps.json": {step: "success" if passed else "failure" for step in report_result.STEPS},
            "changes.json": {"passed": True, "listing": LISTING_PATH, "changes": [], "problems": []},
            "tool.json": {"version": "0.1.0", "installed": True, "detail": "checksum and build provenance checked"},
            "result.json": {
                "passed": passed,
                "checks": [
                    {"name": "manifest", "passed": True, "detail": "format 1"},
                    {"name": "verdicts", "passed": passed, "detail": "" if passed else "CORE-04.1 is FAIL"},
                ],
                "requirements": [
                    {"id": "CORE-01", "verdict": "PASS"},
                    {"id": "CORE-04", "verdict": "PASS" if passed else "FAIL"},
                ],
            },
            "submission.json": {"passed": True, "problems": []},
        }
        files.update(overrides)
        for name, content in files.items():
            path = self.artifact / name
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")

    def github(self, **overrides) -> FakeGitHub:
        pull = {"state": "open", "head": {"sha": HEAD_SHA}}
        files = [{"filename": f"{LISTING_PATH}/{name}", "status": "added"}
                 for name in ("manifest.json", "results.json", "submission.toml")]
        arguments = {"pull": pull, "files": files}
        arguments.update(overrides)
        return FakeGitHub(**arguments)

    def report(self, github: FakeGitHub, **environment) -> str:
        return report_result.report(self.artifact, dict(ENVIRONMENT, **environment), github)

    def comment(self, github: FakeGitHub) -> str:
        bodies = [body["body"] for method, path, body in github.writes if path.endswith("/comments")]
        self.assertEqual(len(bodies), 1)
        return bodies[0]

    def labels(self, github: FakeGitHub) -> tuple[list, list]:
        added = [body["labels"] for method, path, body in github.writes if method == "POST" and path.endswith("/labels")]
        removed = [path.rsplit("/", 1)[1] for method, path, body in github.writes if method == "DELETE"]
        return added, removed

    def test_passing_check(self):
        github = self.github()
        self.assertIn("posted", self.report(github))
        body = self.comment(github)
        self.assertTrue(body.startswith(report_result.MARKER))
        self.assertIn("### Bundle check: passed", body)
        self.assertIn(f"Listing `{LISTING_PATH}`, checked with tslan-cert 0.1.0", body)
        self.assertIn("| verify: manifest | passed | format 1 |", body)
        self.assertIn("Requirements: 2 PASS", body)
        self.assertEqual(self.labels(github), ([["checks passed"]], ["checks%20failed"]))
        self.assertIn(("POST", "/repos/tslan-org/cert/issues/7/comments"), [write[:2] for write in github.writes])

    def test_failing_check(self):
        self.write_artifact(passed=False)
        github = self.github()
        self.report(github, CONCLUSION="failure")
        body = self.comment(github)
        self.assertIn("### Bundle check: failed", body)
        self.assertIn("| verify: verdicts | failed | CORE-04.1 is FAIL |", body)
        self.assertEqual(self.labels(github), ([["checks failed"]], ["checks%20passed"]))

    def test_failed_conclusion_is_a_failure(self):
        github = self.github()
        self.report(github, CONCLUSION="failure")
        self.assertIn("### Bundle check: failed", self.comment(github))

    def test_updates_its_own_comment(self):
        comments = [
            {"id": 5, "user": {"login": "someone"}, "body": report_result.MARKER + " copied"},
            {"id": 9, "user": {"login": "github-actions[bot]"}, "body": report_result.MARKER + "\nold"},
        ]
        github = self.github(comments=comments)
        self.assertIn("updated", self.report(github))
        self.assertEqual(github.writes[0][:2], ("PATCH", "/repos/tslan-org/cert/issues/comments/9"))

    def test_does_not_update_another_users_comment(self):
        comments = [{"id": 5, "user": {"login": "someone"}, "body": report_result.MARKER}]
        github = self.github(comments=comments)
        self.report(github)
        self.assertEqual(github.writes[0][:2], ("POST", "/repos/tslan-org/cert/issues/7/comments"))

    def test_another_commit_writes_nothing(self):
        github = self.github(pull={"state": "open", "head": {"sha": "b" * 40}})
        self.assertIn("nothing to report", self.report(github))
        self.assertEqual(github.writes, [])

    def test_closed_pull_request_writes_nothing(self):
        github = self.github(pull={"state": "closed", "head": {"sha": HEAD_SHA}})
        self.assertIn("not open", self.report(github))
        self.assertEqual(github.writes, [])

    def test_no_listing_writes_nothing(self):
        github = self.github(files=[{"filename": "tools/build-site.py", "status": "modified"}])
        self.assertIn("changes no listing", self.report(github))
        self.assertEqual(github.writes, [])

    def test_files_outside_the_listing_are_never_passed(self):
        files = [
            {"filename": f"{LISTING_PATH}/manifest.json", "status": "added"},
            {"filename": ".github/workflows/check.yml", "status": "modified"},
        ]
        github = self.github(files=files)
        self.report(github)
        body = self.comment(github)
        self.assertIn("### Bundle check: failed", body)
        self.assertIn("cannot be trusted", body)
        self.assertEqual(self.labels(github)[0], [["checks failed"]])

    def test_renamed_from_outside_is_never_passed(self):
        files = [{"filename": f"{LISTING_PATH}/pics.toml", "previous_filename": "tools/build-site.py", "status": "renamed"}]
        github = self.github(files=files)
        self.report(github)
        self.assertIn("cannot be trusted", self.comment(github))

    def test_files_github_does_not_list_are_never_passed(self):
        github = self.github(pull={"state": "open", "head": {"sha": HEAD_SHA}, "changed_files": 3001})
        self.report(github)
        self.assertIn("GitHub lists 3 of the 3001 files it changes", self.comment(github))
        self.assertEqual(self.labels(github)[0], [["checks failed"]])

    def test_pr_number_must_be_a_number(self):
        for bad in ("7; touch /tmp/x", "", "-1", "0", "7\n8", "x" * 40):
            with self.subTest(bad=bad):
                self.write_artifact(**{"pr-number": bad})
                github = self.github()
                with self.assertRaises(report_result.ReportError):
                    self.report(github)
                self.assertEqual(github.writes, [])

    def test_environment_is_checked(self):
        for name, value in (("HEAD_SHA", "main"), ("GITHUB_REPOSITORY", "a b"), ("RUN_URL", "javascript:x")):
            with self.subTest(name=name):
                with self.assertRaises(report_result.ReportError):
                    self.report(self.github(), **{name: value})

    def test_missing_parts_fail(self):
        self.write_artifact(**{"result.json": None, "tool.json": None})
        github = self.github()
        self.report(github)
        body = self.comment(github)
        self.assertIn("### Bundle check: failed", body)
        self.assertIn("| tslan-cert verify | not run |", body)
        self.assertIn("| tslan-cert release | not run |", body)

    def test_unreadable_parts_fail(self):
        self.write_artifact(**{"result.json": "not json", "submission.json": "[1, 2]"})
        github = self.github()
        self.report(github)
        self.assertIn("### Bundle check: failed", self.comment(github))

    def test_untrusted_strings_are_escaped(self):
        result = {
            "passed": True,
            "checks": [{"name": "<img src=x>", "passed": True,
                        "detail": "@everyone see [this](https://example.com) | `code` <script>alert(1)</script>\nnext"}],
            "requirements": [{"id": "@octocat", "verdict": "<b>PASS</b>"}],
        }
        self.write_artifact(**{"result.json": result})
        github = self.github()
        self.report(github)
        body = self.comment(github)
        self.assertNotIn("<img", body)
        self.assertNotIn("<script", body)
        self.assertNotIn("<b>", body)
        self.assertNotIn("](https://example.com)", body)
        self.assertNotIn("@everyone", body)
        self.assertNotIn("@octocat", body)
        self.assertIn("\\| \\`code\\`", body)
        for line in body.splitlines():
            if line.startswith("| verify:"):
                self.assertEqual(line.count("|") - line.count("\\|"), 4, line)

    def test_text(self):
        self.assertEqual(report_result.text("a_b *c* [d](e) @f #1"), "a\\_b \\*c\\* \\[d\\]\\(e\\) @​f \\#1")
        self.assertEqual(report_result.text("x" * 1000, 10), "xxxxxxx...")

    def test_many_requirements_are_cut(self):
        requirements = [{"id": f"CORE-{index:04}", "verdict": "PASS"} for index in range(5000)]
        self.write_artifact(**{"result.json": {"passed": True, "checks": [], "requirements": requirements}})
        github = self.github()
        self.report(github)
        body = self.comment(github)
        self.assertIn("Requirements: 5000 PASS", body)
        self.assertIn("4700 more in the workflow run.", body)

    def test_long_comment_is_cut(self):
        checks = [{"name": f"check {index}", "passed": True, "detail": "y" * 400} for index in range(1000)]
        self.write_artifact(**{"result.json": {"passed": True, "checks": checks, "requirements": []}})
        github = self.github()
        self.report(github)
        body = self.comment(github)
        self.assertLessEqual(len(body), 65536)
        self.assertIn("Cut short; the whole output is in the [workflow run]", body)

    def test_oversized_file_is_not_read(self):
        self.write_artifact(**{"result.json": " " * (report_result.FILE_LIMIT + 1)})
        artifact = report_result.read_artifact(self.artifact)
        self.assertIsNone(artifact.result)

    def test_dry_run_writes_nothing(self):
        github = self.github()
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            message = report_result.report(self.artifact, ENVIRONMENT, github, dry_run=True)
        self.assertIn("would set the label `checks passed`", message)
        self.assertIn("### Bundle check: passed", printed.getvalue())
        self.assertEqual(github.writes, [])


class WorkflowTest(unittest.TestCase):
    """What the workflows must keep, checked as text: the standard
    library has no YAML parser."""

    WORKFLOWS = ROOT / ".github" / "workflows"

    def lines(self, name: str) -> list[str]:
        text = (self.WORKFLOWS / name).read_text(encoding="utf-8")
        return [line for line in text.splitlines() if not line.lstrip().startswith("#")]

    def test_never_pull_request_target(self):
        for workflow in self.WORKFLOWS.glob("*.yml"):
            self.assertNotIn("pull_request_target", "\n".join(self.lines(workflow.name)), workflow.name)

    def test_actions_are_pinned_to_a_major_version(self):
        for workflow in self.WORKFLOWS.glob("*.yml"):
            for line in self.lines(workflow.name):
                if "uses:" in line:
                    self.assertRegex(line.strip(), r"^(- )?uses: [\w.-]+/[\w.-]+@v\d+$", workflow.name)

    def test_every_workflow_sets_permissions(self):
        for workflow in self.WORKFLOWS.glob("*.yml"):
            self.assertRegex("\n".join(self.lines(workflow.name)), re.compile(r"^permissions:", re.M), workflow.name)

    def test_check_is_read_only(self):
        lines = self.lines("check.yml")
        self.assertIn("  pull_request:", lines)
        self.assertFalse([line for line in lines if re.search(r":\s*write\b", line)])

    def test_report_writes_only_comments_and_labels(self):
        writes = sorted(line.strip() for line in self.lines("report.yml") if re.search(r":\s*write\b", line))
        self.assertEqual(writes, ["issues: write", "pull-requests: write"])
        self.assertIn("python3 -I tools/report-result.py", "\n".join(self.lines("report.yml")))


if __name__ == "__main__":
    unittest.main()
