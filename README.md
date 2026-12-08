# tsLAN certifications

The listings of devices certified to the [tsLAN profiles](https://github.com/tslan-org/profiles). A listing keeps the evidence it rests on: the bundle from a run of [tslan-cert](https://github.com/tslan-org/cert-tool), the conformance test tool, with its report, results and captures. Anyone can check a listing, or run the same tests on a unit of the device they own.

## Not open yet

This repository will open for submissions when tslan-cert is complete. Until then it has no listings, and the steps below may still change.

## How certification will work

Certification is self-run, and it happens here:

1. The vendor runs the full suite on the device with a released version of tslan-cert, and checks the bundle with `tslan-cert verify`.
2. The vendor opens a pull request that adds the bundle under `listings/<vendor>/<device>/<firmware>/`.
3. A workflow runs `tslan-cert verify` on the bundle and labels the pull request with the result.
4. A tsLAN maintainer reviews what a workflow cannot check, such as that the submitter speaks for the vendor and that the firmware version is one that ships.
5. Merging the pull request lists the device on the listing site, built from this repository on GitHub Pages, with `listings.json` for anyone who wants the data.

Anyone who reproduces a failure on a listed device will be able to report it here, with their own bundle. A confirmed failure withdraws the listing until a fixed firmware is listed.

The [certification guide](https://github.com/tslan-org/cert-tool/blob/main/docs/guide.md#8-certify-a-device) has the details.

## License

MIT, see [LICENSE](LICENSE).
