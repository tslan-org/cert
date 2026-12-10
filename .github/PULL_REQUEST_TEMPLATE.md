<!--
This repository is not open for submissions yet: it opens when tslan-cert
is complete. Until then, these steps may still change.

To submit a listing, check each item below, then describe the device.
A workflow checks the bundle when you open the pull request, and a tsLAN
maintainer reviews what a workflow cannot.
-->

## Before you open the pull request

- [ ] I ran the full suite with `tslan-cert run --certify` on a **released** version of tslan-cert, not one built from changed source, and `tslan-cert verify` passes on the bundle.
- [ ] The bundle is as the run wrote it: no file added, removed or edited (`verify` checks the hashes).
- [ ] My commits are signed and show as Verified on GitHub.
- [ ] I am submitting from the vendor's GitHub organization, or from a lab on the vendor's behalf, named in `lab`.
- [ ] `submission.toml` is filled in: vendor, device, firmware, contact, profiles and roles.
- [ ] This pull request adds one listing, at `listings/<vendor>/<device>/<firmware>/`, with folder names in lowercase with hyphens, and changes nothing else.
- [ ] The firmware is a version that ships to customers.

## The device

<!-- What the device is, and where its firmware version can be seen. -->

## WARNs and operator answers

<!-- Explain each WARN in the results, and any question the run asked you
     (operator answers), so that the maintainer can judge them. Write
     "None" if there are none. -->
