# Browser support

Facet ships a Chromium MV3 extension and a CDP launcher.

## Matrix

| Browser | Extension | Launcher | Store path | Verified here |
| --- | --- | --- | --- | --- |
| Google Chrome | yes | yes | Chrome Web Store | Chrome 156 on macOS |
| Microsoft Edge | yes | yes | Microsoft Edge Add-ons | Chromium-compatible; not installed on this machine |
| Brave | yes | yes | Chrome Web Store | Brave 156.1.98.60 on macOS: extension **30/30**, launcher **31/31** |
| Chromium | yes | yes | unpacked / enterprise | Chromium-compatible |
| Firefox | — | — | — | Personas carry Firefox values; the extension APIs are Chromium's |
| Safari | — | — | — | Personas carry Safari values; a Safari Web Extension is its own project |

The extension uses Chromium APIs (`chrome.*`, MV3 service worker,
`declarativeNetRequest`, `proxy`, `privacy`, `webRequest`, and MAIN-world
content scripts). Brave and Edge implement that Chromium surface. Firefox's
WebExtensions have a different manifest and proxy API; Safari packages an
extension in its own project with its own signing model.

## Firefox and Safari persona data

Personas exist for Firefox and Safari devices, and `fps list`, `fps show`,
`fps validate`, `fps diff` and the workspace tools treat them like any other.
Applying one to a page happens in Chromium, where the extension runs: it uses
`chrome.*`, MV3 and the `proxy` API. A Firefox build changes the manifest and
the proxy calls, and a Safari build is a separate Xcode project that needs
signing before it loads.

## Using Brave or Edge with the launcher

`fps` chooses Chrome first when several Chromium browsers are installed. Set
`FPSPOOF_CHROME` to a browser binary path, or pass the launcher's `--chrome`
option:

```bash
FPSPOOF_CHROME="/path/to/Brave Browser" fps verify --extension \
  --name chrome-windows-0000
FPSPOOF_CHROME="/path/to/Microsoft Edge" fps launch chrome-windows-0000
```

A release artifact carries the path printed by your browser installation or by
the `--chrome` help text, never a literal path from another machine.

## Shared package

The release ZIP is not branded per browser. Chrome, Edge, and Brave all load the
same `manifest.json`, service worker, options page, popup, and packaged assets.
The `fps launch` path mounts the unpacked extension through CDP's
`Extensions.loadUnpacked`, because branded Chrome 137+ and current Brave builds
ignore `--load-extension` for ordinary launches.
