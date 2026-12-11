# tsLAN certifications

The listings of devices certified to the [tsLAN profiles](https://github.com/tslan-org/profiles). A listing keeps the evidence it rests on: the bundle from a run of [tslan-cert](https://github.com/tslan-org/cert-tool), the conformance test tool, with its report, results and captures. Anyone can check a listing, or run the same tests on a unit of the device they own.

## Not open yet

This repository will open for submissions once the tsLAN profiles are ratified. Until then it has no listings, and the steps below may still change.

## How certification will work

Certification is self-run, and it happens here:

1. The vendor runs the full suite on the device with a released version of tslan-cert, and checks the bundle with `tslan-cert verify`.
2. The vendor opens a pull request that adds the bundle under `listings/<vendor>/<device>/<firmware>/`.
3. A workflow runs `tslan-cert verify` on the bundle and labels the pull request with the result.
4. A tsLAN maintainer reviews what a workflow cannot check, such as that the submitter speaks for the vendor and that the firmware version is one that ships.
5. Merging the pull request lists the device on the listing site, [cert.tslan.org](https://cert.tslan.org/), built from this repository on GitHub Pages, with `listings.json` for anyone who wants the data.

Anyone who reproduces a failure on a listed device will be able to report it here, with their own bundle. A confirmed failure withdraws the listing until a fixed firmware is listed.

The [certification guide](https://github.com/tslan-org/cert-tool/blob/main/docs/guide.md#8-certify-a-device) has the details.

## What is here

| Path | What it is |
|---|---|
| `listings/` | One folder per listing, `listings/<vendor>/<device>/<firmware>/`: the bundle, the vendor's `submission.toml` and, once listed, `status.toml`. [listings/README.md](listings/README.md) describes each file. |
| `tools/` | The scripts the workflows run, in Python with its standard library only |
| `tests/` | Tests for the scripts, on an example listing that is not a real device |
| `.github/` | The workflows, the pull request template, the "Report a failure" form and CODEOWNERS |

## The workflows

- **Check** runs on each pull request. It finds the listing the pull request adds or changes, and checks that the pull request changes only that listing and only the files a listing holds. It then installs the release of tslan-cert that the bundle names, checks the release's checksum and build provenance, runs `tslan-cert verify` on the bundle, with the result for each requirement in the job's summary, and checks `submission.toml` and `status.toml`. It runs with a read-only token, so a pull request from a fork cannot write anything.
- **Report** starts when Check ends. From the default branch, it posts the result as one comment on the pull request, updated on each new push, and sets the label `checks passed` or `checks failed`. It reads Check's result as data only, and checks it against what GitHub says about the pull request first.
- **Site** builds the listing site from the default branch on each change to the listings, and deploys it to GitHub Pages.

## Building the site

With Python 3.11 or later:

```sh
python3 tools/build-site.py
```

It writes the site to `site/`: `index.html`, a page for each listed device beside a copy of its bundle, and `listings.json`. The pages share the design of [tslan.org](https://tslan.org/) and load its stylesheet from there, so they show unstyled without a network connection. To check a listing's `submission.toml` and `status.toml`:

```sh
python3 tools/validate-submission.py listings/<vendor>/<device>/<firmware>
```

To run the tests:

```sh
python3 -m unittest discover -s tests
```

## License

MIT, see [LICENSE](LICENSE).
