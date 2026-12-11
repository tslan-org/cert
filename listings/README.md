# Listings

Each listing is one firmware version of one device, in its own folder:

    listings/<vendor>/<device>/<firmware>/

The folder names come from `submission.toml`: the vendor, the device and the firmware version, in lowercase, with each run of characters other than letters and digits replaced by one hyphen. "Example Audio", "Studio Mic" and "1.2.3" give `listings/example-audio/studio-mic/1-2-3/`.

There are no listings yet: the repository opens for submissions once the tsLAN profiles are ratified.

## What a listing holds

The bundle, as `tslan-cert run --certify` wrote it, unchanged:

| File | What it is |
|---|---|
| `manifest.json` | The tool and its version, the device as the run found it (its entity and firmware version), the profiles tested, and the SHA-256 of every other file of the bundle |
| `results.json` | The result of each test: its requirement, verdict, summary and evidence |
| `report.html` | The report, one page readable offline |
| `junit.xml` | The results for CI systems |
| `pics.toml` | The PICS the run used: what the vendor declares about the device |
| `captures/` | One capture per test, such as `captures/CORE-04.1.pcapng`, with the frames the test used |
| `wireless/` | For AVB Wireless, the capture of the air the capture checks read, `air.pcapng` or `air.pcap`, and of the access point's wired port if one was taken |

Beside the bundle:

| File | Who writes it | What it is |
|---|---|---|
| `submission.toml` | The vendor | The vendor, the device, the firmware version, a contact, the profiles and roles claimed, and the lab if a lab ran the tests |
| `status.toml` | A maintainer | The listing's state: `listed`, `withdrawn` or `superseded`, since when, and why |

A listing holds no other file. `submission.toml` looks like this:

```toml
vendor = "Example Audio"
device = "Studio Mic"
firmware = "1.2.3"
contact = "certification@example.com"
profiles = [ { key = "avb_core", version = "0.9-draft" } ]
roles = ["talker"]
lab = ""            # optional: the lab that ran it
```

and `status.toml` like this:

```toml
state = "listed"    # listed | withdrawn | superseded
since = "2026-12-09"
reason = ""          # for withdrawn or superseded
superseded_by = ""   # firmware that replaces it, if superseded
```

A listing without `status.toml` has been submitted but is not listed yet, and the site leaves it out. A withdrawn or superseded listing stays on the site, marked, with the reason.

## Changing a listing

A listing's bundle stays as it was reviewed. A new firmware version is a new listing, with its own bundle, and the older one is then marked superseded. A listing is withdrawn by setting `state = "withdrawn"` and a reason in its `status.toml`, never by removing it.
