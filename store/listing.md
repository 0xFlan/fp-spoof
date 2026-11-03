# Chrome Web Store listing draft

## Name

Facet

## Short description

Local, offline browser personas with coherent JavaScript and HTTP headers.

## Detailed description

Facet is a local testing and privacy-research tool for making one browser
profile report a coherent set of device values.

It includes:

- generated Chrome, Edge, Brave, macOS, Windows, Linux, iPhone and Safari
  personas;
- deterministic canvas and audio noise, stable across reloads and restarts;
- a popup for switching device, rerolling within pinned fields, and choosing a
  proxy route;
- an advanced Active-Slot Ledger for editing timezone, location, screen, DPR,
  CPU, memory, WebGL, canvas/audio seeds, pins, and network policy;
- request-header rewriting for User-Agent and client hints;
- a local offline workflow with no account, telemetry, or Facet server.

Facet is not an anonymity tool. It does not change your public IP address and
does not claim to defeat every fingerprinting or fraud system. TLS/JA3/JA4,
HTTP/2, TCP, fonts, native GPU behavior, service workers, and public-IP
spoofing remain outside its guarantee. Use a proxy or OS VPN for egress, and use
Facet only on systems you own or have permission to test.

## Category

Developer Tools

## Language

English

## Homepage

https://github.com/0xFlan/fp-spoof

## Support

https://github.com/0xFlan/fp-spoof/issues

## Privacy policy

https://github.com/0xFlan/fp-spoof/blob/main/PRIVACY.md

## Single purpose

Apply a user-selected, coherent browser persona to JavaScript values and HTTP
request headers in the browser, with optional local proxy and WebRTC controls.

## Screenshot

`store/screenshots/editor-light-1280x800.png` — the real advanced editor at
1280×800. The screenshot contains no personal data.

## Submission notes

- Upload `dist/fp-spoof-extension-0.4.0.zip`; do not upload the source tree or
  `dist/release.json`.
- Use the permission justifications in `store/permissions.md`.
- Keep the listing's limits visible; do not use “undetectable”, “anonymous”, or
  “IP spoofing” claims.
- Brave does not need a separate listing; it installs from the Chrome Web Store.
- Microsoft Edge uses the same ZIP in the Edge Add-ons dashboard.
