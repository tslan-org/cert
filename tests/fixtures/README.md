# Test fixtures

`listings/example-audio/studio-mic/1-2-3/` is an example listing for the tests in `tests/test_tools.py`: Example Audio is not a vendor, Studio Mic is not a device, and nothing here comes from a real run. Its bundle passes the checks the tools in `tools/` make, and its manifest's hashes are right, but its captures hold no frames, so `tslan-cert verify` would not accept it.

It lives here, never in the real `listings/` folder, so the listing site never shows it. After changing one of its bundle files, update that file's hash in its `manifest.json`; a test checks them.
