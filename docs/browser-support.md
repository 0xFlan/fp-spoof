# Browser support

Facet ships a Chromium MV3 extension and a CDP launcher.

## Matrix

| Browser | Extension | Launcher | Store path | Verified here |
| --- | --- | --- | --- | --- |
| Google Chrome | yes | yes | Chrome Web Store | Chrome 156 on macOS |
| Microsoft Edge | yes | yes | Microsoft Edge Add-ons | Chromium-compatible; not installed on this machine |
| Brave | yes | yes | Chrome Web Store | Brave 156.1.98.60 on macOS: extension **30/30**, launcher **31/31** |
| Chromium | yes | yes | unpacked / enterprise | Chromium-compatible |
| Firefox | no | no | none | Different WebExtensions APIs and manifest shape; not supported in 0.4.x |
| Safari | no | no | none | Requires a separate Safari Web Extension conversion and signing; not supported in 0.4.x |

The extension uses Chromium APIs (`chrome.*`, MV3 service worker,
`declarativeNetRequest`, `proxy`, `privacy`, `webRequest`, and MAIN-world
content scripts). Brave and Edge implement that Chromium surface. Firefox does
not implement the same manifest and proxy APIs; Safari uses a different
extension project and signing model.

## Using Brave or Edge with the launcher

`fps` chooses Chrome first when several Chromium browsers are installed. Set
`FPSPOOF_CHROME` to a browser binary path, or pass the launcher's `--chrome`
option:

```bash
FPSPOOF_CHROME="/path/to/Brave Browser" fps verify --extension \
  --name chrome-windows-0000
FPSPOOF_CHROME="/path/to/Microsoft Edge" fps launch chrome-windows-0000
```

Do not use a literal path from another machine in a release artifact. Use the
path printed by your browser installation or the `--chrome` help text.

## Shared package

The release ZIP is not branded per browser. Chrome, Edge, and Brave all load the
same `manifest.json`, service worker, options page, popup, and packaged assets.
The `fps launch` path mounts the unpacked extension through CDP's
`Extensions.loadUnpacked`, because branded Chrome 137+ and current Brave builds
ignore `--load-extension` for ordinary launches.
