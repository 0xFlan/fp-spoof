# Extension store readiness

Facet 0.4.0 ships one Chromium MV3 package for Chrome, Microsoft Edge, and
Brave. The package is built by `python tools/build_release.py` and validated by:

```bash
python tools/store_check.py extension
python tools/store_check.py dist/fp-spoof-extension-0.4.0.zip
python tools/portable_scan.py dist
```

## Supported stores

| Store | Package | Status |
| --- | --- | --- |
| Chrome Web Store | `dist/fp-spoof-extension-0.4.0.zip` | Ready for submission |
| Microsoft Edge Add-ons | the same ZIP | Ready for submission |
| Brave | Chrome Web Store / unpacked Chromium package | Tested on Brave 156.1.98.60 |
| Firefox Add-ons | none | Not supported in 0.4.x |
| Safari App Extension | none | Not supported in 0.4.x |

Brave uses Chromium's extension engine and accepts the same MV3 package. No
Brave-specific source branch or build is required.

## Chrome Web Store fields

Use `store/listing.md` for the listing copy and `store/permissions.md` for the
permission justifications. The privacy-policy URL, after the repository changes
are on `main`, is:

```text
https://github.com/0xFlan/fp-spoof/blob/main/PRIVACY.md
```

The support URL is:

```text
https://github.com/0xFlan/fp-spoof/issues
```

## Assets

The 1280×800 PNG under `store/screenshots/` is a submission screenshot. It is
generated from the real editor surface at 1280×800 and has no alpha channel.
Chrome and Edge accept 1280×800 or 640×400 screenshots.

## Review boundaries

The listing must describe Facet as a local testing and privacy-research tool,
not as an anonymity or undetectability product. The following remain explicit
limits in the listing, README, and permission notes:

- no public-IP spoofing; use a proxy or OS VPN;
- no TLS/JA3/JA4, HTTP/2, TCP, font or native-GPU spoofing;
- service workers and local date setters are outside the JavaScript guarantee;
- a proxy can see the traffic it carries, and proxy credentials are stored in
  the browser profile because Chrome needs them for authentication.

The submission carries no claim such as "undetectable", "anonymous", or "changes
your IP address"; those claims are false for this product.

## Store operations: public versus private

This public repository carries the material a reviewer or contributor needs to
inspect and reproduce the package:

- the extension source and manifest, including the package layout;
- `tools/store_check.py` and the other packaging and policy checks;
- `store/listing.md`, `store/permissions.md`, and the 1280x800 screenshot;
- `PRIVACY.md`, the public privacy policy;
- the public issue tracker used as the support URL.

Publisher operations belong in a separate private ops repository or operations
system, never in this public history:

- publisher-account details and store-console access;
- private support addresses and reviewer correspondence;
- submission IDs, review decisions, and release-approval records;
- pricing, entitlement, refund, and billing configuration;
- API keys, signing credentials, and any other secret value.

Credentials and private operations details stay out of public issues, commits,
screenshots, and release ZIPs. The public package checks stay public
because they are evidence; the account and commercial operations around them
stay private. This repository does not contain or link to a private ops repo;
that separation is an operational requirement, not a claim that such a repo has
already been created.
