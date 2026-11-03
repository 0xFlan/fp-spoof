# Facet privacy policy

Facet is a local browser-persona tool. This policy covers the Facet browser
extension and the `fps` command-line launcher.

## Data the extension handles

The extension stores the following in your browser's local extension storage:

- generated personas and the active persona;
- overrides, pins, imported profiles and workspace state;
- UI settings;
- proxy route settings and, if you enter them, proxy credentials.

The extension does not transmit this data to Facet or to a third party. It makes
no analytics, telemetry, advertising or account requests. Its runtime fetches
are for packaged extension files only.

A proxy you configure is a separate service. The proxy operator can see the
traffic it carries. A proxy password is stored in the browser profile because
the browser needs it for authentication.

## Data the command-line tools handle

`fps` stores personas and settings in a local SQLite database and local files
under `FPSPOOF_HOME` (by default `~/.fp-spoof`). It does not have an account or a
Facet server.

`fps egress` is an explicit opt-in request to a public-IP service (ipinfo.io by
default). `fps launch` opens the URL you choose. Neither action is performed by
the extension.

## Retention and deletion

You control local data. The extension has **Clear local data** and **Reset this
device** controls. The CLI can delete personas, and removing `FPSPOOF_HOME`
removes its local database and generated extension mirror. Browser extension
storage is removed when you remove the extension or clear its site data.

## Permissions

The extension requests only the permissions needed to apply a persona, store
its settings, rewrite request headers, configure a proxy, and apply the WebRTC
policy described in the README. `store/permissions.md` gives the submission
justification for each permission.

## Contact

Privacy questions can be raised at
[github.com/0xFlan/fp-spoof/issues](https://github.com/0xFlan/fp-spoof/issues).
