"""The rules a listing follows, shared by the tools in this folder.

A listing is a folder `listings/<vendor>/<device>/<firmware>/` holding a
bundle written by `tslan-cert run --certify`, plus `submission.toml`
from the vendor and, once a maintainer lists it, `status.toml`. The
fields follow the bundle contract that `tslan-cert verify` follows.

Python 3.11 standard library only.
"""

from __future__ import annotations

import datetime
import json
import re
import tomllib
import unicodedata
from pathlib import Path

#: The folder that holds every listing, from the repository's root.
LISTINGS_FOLDER = "listings"

#: A folder name: lowercase letters and digits, words joined by hyphens.
NAME_PATTERN = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")

#: The files of a bundle at the top of a listing, apart from captures.
BUNDLE_FILES = ("manifest.json", "results.json", "report.html", "junit.xml", "pics.toml")

#: The files a listing adds beside its bundle.
LISTING_FILES = ("submission.toml", "status.toml")

#: The folder of a bundle that holds its captures, one pcapng per test.
CAPTURES_FOLDER = "captures"

#: A capture's file name, such as `CORE-04.1.pcapng`.
CAPTURE_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.pcapng")

#: The folder of a bundle that holds, for AVB Wireless, the capture of
#: the air its capture checks read, and of the access point's wired port.
WIRELESS_FOLDER = "wireless"

#: The files of the wireless folder, as the operator took each capture.
WIRELESS_FILES = ("air.pcapng", "air.pcap", "wired.pcapng", "wired.pcap")

#: The states of a listing, in `status.toml`.
STATES = ("listed", "withdrawn", "superseded")

#: The fields of `submission.toml`, and whether each is required.
SUBMISSION_FIELDS = {
    "vendor": True,
    "device": True,
    "firmware": True,
    "contact": True,
    "profiles": True,
    "roles": True,
    "lab": False,
}

#: The fields of `status.toml`, and whether each is required.
STATUS_FIELDS = {
    "state": True,
    "since": True,
    "reason": False,
    "superseded_by": False,
}

PROFILE_KEY_PATTERN = re.compile(r"[a-z][a-z0-9_]*")
ROLE_PATTERN = re.compile(r"[a-z][a-z0-9_-]*")
CONTACT_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def folder_name(text: str) -> str:
    """The folder name for a vendor, device or firmware version.

    Lowercase, with accents dropped and every run of characters other
    than letters and digits made one hyphen: "Example Audio" gives
    `example-audio`, and "1.2.3" gives `1-2-3`.
    """
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


def is_allowed_file(relative_path: str) -> bool:
    """Whether a path inside a listing folder names a file a listing may hold."""
    parts = relative_path.split("/")
    if len(parts) == 1:
        return parts[0] in BUNDLE_FILES or parts[0] in LISTING_FILES
    if len(parts) == 2 and parts[0] == CAPTURES_FOLDER:
        return CAPTURE_PATTERN.fullmatch(parts[1]) is not None
    if len(parts) == 2 and parts[0] == WIRELESS_FOLDER:
        return parts[1] in WIRELESS_FILES
    return False


def read_toml(path: Path) -> tuple[dict | None, list[str]]:
    """Reads a TOML file, returning its table, or None and the problem."""
    try:
        with path.open("rb") as file:
            return tomllib.load(file), []
    except FileNotFoundError:
        return None, [f"{path.name} is missing"]
    except (OSError, tomllib.TOMLDecodeError, UnicodeDecodeError) as error:
        return None, [f"{path.name} could not be read: {error}"]


def read_json(path: Path) -> tuple[object | None, list[str]]:
    """Reads a JSON file, returning its value, or None and the problem."""
    try:
        with path.open("rb") as file:
            return json.load(file), []
    except FileNotFoundError:
        return None, [f"{path.name} is missing"]
    except (OSError, ValueError) as error:
        return None, [f"{path.name} could not be read: {error}"]


def _check_fields(data: dict, fields: dict[str, bool], file_name: str) -> list[str]:
    problems = []
    for key in data:
        if key not in fields:
            problems.append(f"{file_name}: unknown field `{key}`")
    for key, required in fields.items():
        if required and key not in data:
            problems.append(f"{file_name}: `{key}` is missing")
    return problems


def _check_text(data: dict, key: str, file_name: str, required: bool) -> list[str]:
    if key not in data:
        return []
    value = data[key]
    if not isinstance(value, str):
        return [f"{file_name}: `{key}` must be a string"]
    if "\n" in value or "\r" in value:
        return [f"{file_name}: `{key}` must be one line"]
    if required and not value.strip():
        return [f"{file_name}: `{key}` is empty"]
    return []


def check_submission(data: dict) -> list[str]:
    """The problems with the fields of a `submission.toml`."""
    file_name = "submission.toml"
    problems = _check_fields(data, SUBMISSION_FIELDS, file_name)
    for key in ("vendor", "device", "firmware", "contact"):
        problems += _check_text(data, key, file_name, required=True)
    problems += _check_text(data, "lab", file_name, required=False)
    for key in ("vendor", "device", "firmware"):
        value = data.get(key)
        if isinstance(value, str) and value.strip() and not folder_name(value):
            problems.append(f"{file_name}: `{key}` needs at least one letter or digit")
    contact = data.get("contact")
    if isinstance(contact, str) and contact.strip() and not CONTACT_PATTERN.fullmatch(contact):
        problems.append(f"{file_name}: `contact` must be an email address")
    problems += _check_profiles(data.get("profiles"), file_name)
    problems += _check_roles(data.get("roles"), file_name)
    return problems


def _check_profiles(profiles: object, file_name: str) -> list[str]:
    if profiles is None:
        return []
    if not isinstance(profiles, list) or not profiles:
        return [f"{file_name}: `profiles` must list at least one profile"]
    problems = []
    seen = set()
    for index, profile in enumerate(profiles, start=1):
        where = f"{file_name}: profile {index}"
        if not isinstance(profile, dict):
            problems.append(f"{where} must be a table with `key` and `version`")
            continue
        for key in profile:
            if key not in ("key", "version"):
                problems.append(f"{where}: unknown field `{key}`")
        key = profile.get("key")
        version = profile.get("version")
        if not isinstance(key, str) or not PROFILE_KEY_PATTERN.fullmatch(key):
            problems.append(f"{where}: `key` must be a profile key such as `avb_core`")
        elif key in seen:
            problems.append(f"{where}: `{key}` is listed twice")
        else:
            seen.add(key)
        if not isinstance(version, str) or not version.strip() or any(
            character.isspace() for character in version
        ):
            problems.append(f"{where}: `version` must be a version such as `0.9-draft`")
    return problems


def _check_roles(roles: object, file_name: str) -> list[str]:
    if roles is None:
        return []
    if not isinstance(roles, list) or not roles:
        return [f"{file_name}: `roles` must list at least one role"]
    problems = []
    seen = set()
    for role in roles:
        if not isinstance(role, str) or not ROLE_PATTERN.fullmatch(role):
            problems.append(f"{file_name}: role {role!r} must be a lowercase name such as `talker`")
        elif role in seen:
            problems.append(f"{file_name}: role `{role}` is listed twice")
        else:
            seen.add(role)
    return problems


def since_text(value: object) -> str | None:
    """The `since` of a `status.toml` as YYYY-MM-DD, or None if it is not a date.

    It may be written as a string or as a TOML date.
    """
    if isinstance(value, datetime.datetime):
        return None
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    return None


def check_status(data: dict) -> list[str]:
    """The problems with the fields of a `status.toml`."""
    file_name = "status.toml"
    problems = _check_fields(data, STATUS_FIELDS, file_name)
    state = data.get("state")
    if "state" in data and state not in STATES:
        problems.append(f"{file_name}: `state` must be one of {', '.join(STATES)}")
    if "since" in data and since_text(data["since"]) is None:
        problems.append(f"{file_name}: `since` must be a date such as 2026-12-09")
    problems += _check_text(data, "reason", file_name, required=False)
    problems += _check_text(data, "superseded_by", file_name, required=False)
    reason = data.get("reason", "")
    superseded_by = data.get("superseded_by", "")
    if state in ("withdrawn", "superseded") and not (isinstance(reason, str) and reason.strip()):
        problems.append(f"{file_name}: a {state} listing needs a `reason`")
    if state == "superseded" and not (isinstance(superseded_by, str) and superseded_by.strip()):
        problems.append(f"{file_name}: a superseded listing needs `superseded_by`")
    if state in ("listed", "withdrawn") and isinstance(superseded_by, str) and superseded_by.strip():
        problems.append(f"{file_name}: `superseded_by` is only for a superseded listing")
    return problems


def manifest_profiles(manifest: dict) -> list[tuple[str, str]] | None:
    """The profiles a manifest names, as (key, version), or None if unreadable."""
    profiles = manifest.get("profiles")
    if not isinstance(profiles, list):
        return None
    pairs = []
    for profile in profiles:
        if not isinstance(profile, dict):
            return None
        pairs.append((str(profile.get("key")), str(profile.get("version"))))
    return pairs


def check_listing(folder: Path) -> list[str]:
    """The problems with a listing folder's `submission.toml` and
    `status.toml`, on their own and against the folder's names and the
    bundle's `manifest.json`.

    The bundle itself is `tslan-cert verify`'s to check.
    """
    problems = []
    names = (folder.parent.parent.name, folder.parent.name, folder.name)
    for name in names:
        if not NAME_PATTERN.fullmatch(name):
            problems.append(f"folder `{name}` must be lowercase letters and digits joined by hyphens")

    submission, read_problems = read_toml(folder / "submission.toml")
    problems += read_problems
    if submission is not None:
        problems += check_submission(submission)
        problems += _check_folder_names(submission, names)

    if (folder / "status.toml").exists():
        status, read_problems = read_toml(folder / "status.toml")
        problems += read_problems
        if status is not None:
            problems += check_status(status)
            problems += _check_superseded_by(status, folder)

    manifest, read_problems = read_json(folder / "manifest.json")
    problems += read_problems
    if submission is not None and isinstance(manifest, dict):
        problems += _check_against_manifest(submission, manifest)
    elif manifest is not None and not isinstance(manifest, dict):
        problems.append("manifest.json must hold an object")
    return problems


def _check_folder_names(submission: dict, names: tuple[str, str, str]) -> list[str]:
    problems = []
    for key, name in zip(("vendor", "device", "firmware"), names):
        value = submission.get(key)
        if isinstance(value, str) and folder_name(value) and folder_name(value) != name:
            problems.append(
                f"the {key} folder is `{name}`, but submission.toml's {key} "
                f"{value!r} gives `{folder_name(value)}`"
            )
    return problems


def _check_superseded_by(status: dict, folder: Path) -> list[str]:
    superseded_by = status.get("superseded_by")
    if status.get("state") != "superseded" or not isinstance(superseded_by, str):
        return []
    name = folder_name(superseded_by)
    if not name:
        return []
    if name == folder.name:
        return ["status.toml: a listing cannot supersede itself"]
    if not (folder.parent / name).is_dir():
        return [f"status.toml: firmware {superseded_by!r} has no listing at `{name}` beside this one"]
    return []


def _check_against_manifest(submission: dict, manifest: dict) -> list[str]:
    problems = []
    dut = manifest.get("dut")
    firmware = dut.get("firmware") if isinstance(dut, dict) else None
    claimed_firmware = submission.get("firmware")
    if isinstance(firmware, str) and isinstance(claimed_firmware, str) and firmware != claimed_firmware:
        problems.append(
            f"submission.toml gives firmware {claimed_firmware!r}, but the device "
            f"reported {firmware!r} in the run"
        )
    tested = manifest_profiles(manifest)
    claimed = submission.get("profiles")
    if tested is not None and isinstance(claimed, list):
        claimed_pairs = sorted(
            (str(profile.get("key")), str(profile.get("version")))
            for profile in claimed
            if isinstance(profile, dict)
        )
        if claimed_pairs != sorted(tested):
            problems.append(
                "submission.toml's profiles are not the ones the run tested: "
                f"it claims {_profile_list(claimed_pairs)}, the run tested {_profile_list(sorted(tested))}"
            )
    return problems


def _profile_list(pairs: list[tuple[str, str]]) -> str:
    if not pairs:
        return "none"
    return ", ".join(f"{key} {version}" for key, version in pairs)
