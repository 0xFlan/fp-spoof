# Facet

**Product name:** Facet. The repository and Python distribution remain
`fp-spoof`, and the 0.4.1 CLI remains `fps`; the competitive and naming decision
is in [`docs/COMPETITIVE-COUNCIL.md`](docs/COMPETITIVE-COUNCIL.md).

Facet makes one browser look like many different devices. It creates
"personas": sets of values that a real device reports to websites. It stores the
personas in a local database and applies one in three shapes:

- with a Chrome or Edge extension, while you browse normally;
- with a launcher that starts a clean browser and applies the persona through
  the DevTools Protocol;
- with `fps browse`, which keeps a persona browser alive for an AI agent to
  drive one command at a time, and `fps agent` for fetching and rendering pages.

**Release:** 0.4.1

The generator and extension package no telemetry and make no network calls of
their own. `fps egress` is an opt-in request to a third-party IP service,
`fps agent` fetches only the URLs you pass it, and `fps launch` opens the URL
you choose. No account is required.

This README follows the plain-language principles of ISO 24495-1: make the
information relevant, findable, understandable, and usable.

## Contents

1. [What this project does](#1-what-this-project-does)
2. [What you need](#2-what-you-need)
3. [Install](#3-install)
4. [Quick start](#4-quick-start)
5. [Use the extension](#5-use-the-extension)
6. [Use the launcher](#6-use-the-launcher)
7. [Compare the extension and the launcher](#7-compare-the-extension-and-the-launcher)
8. [Check that it works](#8-check-that-it-works)
   - [Let an agent browse](#let-an-agent-browse)
   - [Work with an AI](#work-with-an-ai)
9. [Commands](#9-commands)
10. [How personas stay consistent](#10-how-personas-stay-consistent)
11. [Location and network](#11-location-and-network)
12. [Signals and where they come from](#12-signals-and-where-they-come-from)
13. [Performance](#13-performance)
14. [GUI coverage audit](#14-gui-coverage-audit)
15. [Project layout](#15-project-layout)
16. [Tests](#16-tests)
17. [License](#17-license)

## 1. What this project does

A browser fingerprint is the set of details a website can read from your
browser. Examples are the user agent string, screen size, timezone, language,
number of CPU cores, and graphics card name. Websites use these details to
recognise a browser.

A persona replaces those details with a consistent set for a different device.
The values must agree with each other. For example:

- a Safari persona does not report `deviceMemory`;
- an iPhone persona does not report the Windows platform string;
- a 4K screen does not come with a 1366-pixel-wide viewport.

Facet changes two layers:

- **JavaScript values** that a page can read, such as `navigator.userAgent`,
  `screen.width`, `Intl.DateTimeFormat`, and WebGL renderer strings;
- **HTTP request headers**, such as `User-Agent`, `Accept-Language`, and
  `sec-ch-ua`.

TLS is created below the extension boundary, so the ClientHello is set by a
different path: the optional local uTLS bridge, `fps launch --tls`, which routes
through `ja3proxy`. Section 11.3 covers the bridge.

## 2. What you need

- Python 3.9 or later.
- Chrome, Chromium, Brave, or Edge for the live checks. The extension works
  in Chrome, Edge, and Brave.
- Node.js for the JavaScript syntax checks and the schema harness.
- macOS, Linux, or Windows. The verified results in this README come from
  Chrome 156 on macOS.

The project has no runtime Python dependencies. The test suite needs `pytest`.

### 2.1 Browser support

| Browser | Extension | Launcher | Store path |
| --- | --- | --- | --- |
| Google Chrome | yes | yes | Chrome Web Store |
| Microsoft Edge | yes | yes | Edge Add-ons, same ZIP |
| Brave | yes | yes | Chrome Web Store, same ZIP |
| Chromium | yes | yes | unpacked or enterprise |
| Firefox | persona data | persona data | Firefox personas are applied by the Chromium browsers above |
| Safari | persona data | persona data | Safari personas are applied by the Chromium browsers above |

Brave and Edge use Chromium's extension APIs, so they load the same MV3
package. Firefox and Safari are covered as *devices*: their persona data is
generated, validated and applied by the Chromium browsers above, which is what a
site reads. The full compatibility notes and test evidence are in
[`docs/browser-support.md`](docs/browser-support.md).

## 3. Install

The wheel and sdist contain the catalog, location table, and the complete
extension. Choose one of these supported paths.

### 3.1 Install from the repository

```bash
cd fp-spoof
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

This installs the `fps` command. Run `fps --help` to see every command.
The UI council decision, conflict record, and control-by-control map are in
[`docs/ui-council.md`](docs/ui-council.md). The 2026-11-04 popup-tune decision
is in [`docs/ui-council-2026-11-04.md`](docs/ui-council-2026-11-04.md).
Installed-command assets live under `<environment>/share/fp-spoof`. The first
installed command copies the extension into `$FPSPOOF_HOME/extension`
(`~/.fp-spoof/extension` by default) because the generated persona mirror must
be writable.

### 3.2 Install a built wheel or sdist

From the directory containing the artifact:

```bash
python -m pip install fp_spoof-0.4.1-py3-none-any.whl
# or
python -m pip install fp_spoof-0.4.1.tar.gz
```

Both artifacts include the runtime assets. The source tree is not needed after
the install completes.

### 3.3 Editable development install

```bash
python -m pip install -e ".[dev]"
```

An editable install keeps the repository's `extension/` directory as the
writable workspace. That is the same layout developers and the test suite use.

### 3.4 Store package

Facet ships one Chromium MV3 package for Chrome, Edge, and Brave. The package is
validated for store submission with:

```bash
python tools/store_check.py extension
python tools/store_check.py dist/fp-spoof-extension-0.4.1.zip
```

The submission copy, privacy policy, permission justifications, screenshot,
and review boundaries are in [`store/README.md`](store/README.md). The policy
itself is [`PRIVACY.md`](PRIVACY.md).

## 4. Quick start

```bash
fps gen --all           # two screen variants per desktop browser/platform pair
fps list                # list the stored personas
fps show chrome-windows-0000
fps validate            # re-check every stored persona
```

`fps gen` writes two files that the extension reads:

- `extension/personas.json`: the persona list;
- `extension/geo.json`: the timezone-to-city table used to check location.

To create more personas:

```bash
fps gen -b chrome -p mac -n 5 --seed 100
fps stats               # entropy and how much personas differ
```

`fps gen --all` creates fifteen personas: two whole-persona screen variants
for each of the seven supported desktop browser/platform pairs, plus one iOS
persona. The two variants use real screen tuples from the catalog and are
validated as complete personas, so the popup's screen tuner has a real choice
without a test-only preset.

## 5. Use the extension

The extension is the everyday option. It works in your normal browser profile.

### 5.1 Load the extension

1. Run `fps gen --all`.
2. Open `chrome://extensions`.
3. Turn on **Developer mode**.
4. Click **Load unpacked**.
5. Select the folder printed by `fps extension` (source checkout: `extension/`;
   installed: `$FPSPOOF_HOME/extension`).
6. Click the toolbar icon.
7. Pick a persona.
8. Turn the switch on.

After you run `fps gen` again, click **Reload** on the extension card. The popup
reads the persona list from `personas.json`, not from the network.

The extension injects `src/patch.js` into every page. It also rewrites
`User-Agent`, `Accept-Language` and `sec-ch-ua*` request headers with
`declarativeNetRequest`. A Safari or Firefox persona has the client-hint headers
removed instead: neither engine sends them, so a Safari user agent arriving with
`Sec-CH-UA` naming `Google Chrome` is the one field a server reads before any
script runs.

#### Permissions

Every manifest permission is listed here with its purpose. Proxy, privacy and
WebRequest access stay required: the launcher reads the applied route and
authentication state directly from the service worker, and optional permissions
would leave those APIs undefined until a user gesture, which a
launcher-started browser does not produce. The alternative was functional drift between the UI and verification
path, so the permissions remain explicit.

| Permission | Why it exists |
| --- | --- |
| `storage` | Stores the active persona, overrides, pins, imports, workspace state and UI settings in the browser profile. |
| `scripting` | Injects the persona patch into the active tab and chrome-extension self-check pages. |
| `tabs` | Finds the active tab for **Apply to this tab** and reports how many open tabs need a reload. |
| `webNavigation` | Re-applies the persona after a top-level navigation. |
| `declarativeNetRequest` | Rewrites `User-Agent`, `Accept-Language` and client-hint request headers. |
| `proxy` | Applies the selected route with Chrome's proxy API. |
| `privacy` | Applies the WebRTC non-proxied-UDP policy when a proxy is active and the guard is on. |
| `webRequest` | Supplies HTTP proxy credentials through `onAuthRequired`; credentials stay in extension storage. |

The extension also declares `<all_urls>` host access because a persona must be
available on whatever site the user visits. It makes no network requests of its
own; all runtime fetches are packaged extension files.

`fps gen` also writes `src/persona.js`. A content script runs that file and then
`patch.js` in the page's main world at `document_start`. The values are in place
before the page runs its first script. No storage round trip is needed, so there
is no race.

### 5.2 The popup

The popup is the first-run surface. If `fps gen` has not created any personas,
it shows the exact command to run instead of only a disabled picker. The popup
answers three questions you ask often:

- **Who am I?** Switch device and reroll within your pinned fields.
- **Where am I?** Open **Location & network** and pick a city. The timezone and
  the coordinates move together.
- **What is my IP?** The IP row names the route Chrome uses: a proxy, direct, or
  the operating system route.

The **Location & network** panel also sets the route:

- **System / VPN** follows the operating system route.
- **Direct** ignores the system proxy.
- **Proxy server** uses the scheme, host, and port you enter. Choose `http`,
  `https`, `socks4`, or `socks5`. If the address stays the same, its bypass list
  and HTTP credentials stay. A new address does not inherit the old credentials.
  Chrome's proxy API takes no SOCKS credentials. Choosing `socks4` or `socks5`
  drops the username and password in the popup. For authenticated SOCKS5, store
  the provider URL on the persona with `fps proxy`, then run `fps relay NAME`
  for the extension or `fps launch NAME` for the launcher. Both use a loopback
  relay that performs the upstream authentication.

Below the route controls are four shuffle buttons: **Screen**, **CPU**, **GPU**,
and **Noise**. Each one changes only its own group. A pinned group refuses to
change and shows a message. The editor has the same groups plus a visible
checkbox scope and **Shuffle selected** action.

A collapsed **Tune device** panel adds three grouped picks: **Screen & pixel
ratio**, **CPU & memory**, and **GPU renderer**. Each pick comes from a
generated persona for the same operating system, so choosing one changes the
whole bundle rather than a single free-form number. The shipped `fps gen --all`
mirror contains two whole-persona screen variants per desktop pair, so the
screen control is a real choice out of the box. **Rotate noise** changes the
stable canvas and audio seeds. The city picker remains the only quick location
control; it moves timezone and coordinates together, while language and the
remaining identity fields stay out of the quick path. User-agent, client hints,
platform and touch points travel with the device, so switching the device moves
all of them together. A fatal incoherence is shown and refused before anything
is written; warnings are saved with the warning visible. **Copy `fps verify`
command** puts the exact command for the active persona on the clipboard, ready
to run.

### 5.3 The advanced page

Open it with **Advanced →** in the popup, or from the extension options.

The advanced page is the **Active-Slot Ledger**: a device rail on the left and a
vertical ledger of persona groups on the right. The rail marks the active
device. Selecting a row edits that device without changing what every tab
reports; **Use for spoofing** makes the selected row active. This is the same
`active` slot the popup writes.

The advanced page edits one field at a time:

- timezone and ordered languages;
- city and coordinates;
- screen size and device pixel ratio;
- CPU cores and memory;
- WebGL renderer;
- canvas and audio seeds;
- pins.

A section picker at the top jumps to any card and opens the group that contains
it. **Identity**, **Locale & location**, **Coherence** and **Network** stay
visible; **Device details**, **Randomize & pins**, and **Profiles & applied**
start collapsed. Each card has its own **Pin** button. The **Randomize** card has
checkboxes for **Screen**, **CPU**, **GPU**, and **Noise**; **Shuffle selected**
changes only the checked groups, and the four single-group buttons remain as
shortcuts. Screen/CPU/GPU shuffles copy values from another generated device,
preferring the same operating system; Noise rotates the seeded noise. Pinned
groups are skipped. Shuffles are not saved until you click **Save**.

The Network card has a **WebRTC leak guard** choice. **Filter local/private ICE
candidates** is the default, and it also removes any candidate whose address is a
public IP: no candidate that reaches page script names this machine, while relay
candidates stay because their address belongs to the relay. **Off** disables the
filter and is marked as a warning. The address a peer learns still follows the
route you choose, and STUN reports what the network sees.

**Janus** names the dual-surface guarantee: the JavaScript values and request
headers come from one persona. **Hecate** adds the network and WebRTC policy.
The Coherence card says this in place; `fps verify` is the observed proof.

While you edit, **Unsaved changes** appears in the toolbar. **Undo** and
**Redo** step through field edits and shuffles; **Discard** restores the saved
persona. Switching devices or leaving the page with pending edits asks before
discarding them.

### 5.4 Pins and rerolls

Pins control what a reroll may change. For example, pin **OS** and
**Language / TZ**. Reroll then switches to another generated device inside that
envelope. It does not shuffle every field at once.

If the pins leave only the current persona, reroll rotates its noise seeds
unless **Noise** is also pinned; in that case it leaves the persona unchanged
and says so.

The popup buttons and the advanced page section buttons use the same stored pin
list. If you unpin a field in one place, it is unpinned in the other.

### 5.5 Identity fields that move as a bundle

Three values follow the selected device instead of being typed in, so the story
they tell stays consistent. Switch **device** to change them.

| Field | Why it travels with the device |
| --- | --- |
| `userAgent`, `userAgentData.brands` | A user agent that disagrees with the platform, brands, or headers is easier to detect than an unmodified browser. Switch **device** to change it. |
| `navigator.platform`, `platformKey` | This is a legacy alias, such as `Win32` on 64-bit Windows. Editing it by hand makes it disagree with the user agent. |
| `availWidth`, `availHeight` | Derived from the screen size and the operating system bars, so they always fit the screen the device reports. |

Every other control offers values that a real device reports:

- memory is 4, 8, 16, or 32 GB (4 or 8 GB on iOS);
- pixel ratio is 1, 1.25, 1.5, 2, or 3;
- the WebGL list contains only renderers that this generator produced for the
  same operating system.

The coherence panel still lists values that are possible but unusual, such as a
Tokyo timezone with `en-US`, or an iOS device at 1× pixel ratio. Errors block
**Save**. Warnings do not, because studying detection is a valid use.

### 5.6 Changing egress

The public address a site sees comes from the route: the persona's proxy, or the
operating system route, including an OS-level VPN. Choose it in **Location &
network**, or from the CLI with `fps proxy NAME --url ...`. For a SOCKS5 provider
with credentials, `fps relay NAME` keeps the authenticated loopback relay up
while the extension uses it.

A stable exit joins visits even when the browser identity changed, so the tool
keeps a **route pool** and gives each persona its own exit. Paste provider URLs
(one per line) into `~/.fp-spoof/proxies.txt`, or `fps pool add URL...`, which
probes each one first and drops dead entries. `fps gen` and `fps browse open
--fresh` claim a free route automatically, preferring the persona's country and
never one another persona holds. When a site refused the address, `fps browse
evade` moves the exit alone; `fps browse swap` moves the exit with the
device; `--keep-route` stays on the old IP for destinations that pin sessions to
it. A route URL carries provider credentials, so the file is owner-only (`0600`)
and the pool cache (`proxies.json`) holds only the exit IP it was probed at.

Routes are proxies, not VPNs: a VPN reroutes the whole OS and is left to the
System / VPN route. For a proxied route the launcher also forces DNS through the
proxy (`--host-resolver-rules=MAP * ~NOTFOUND` plus `--dns-prefetch-disable`),
with the proxy host and `stun.l.google.com` excluded because they cannot be
resolved through the proxy; SOCKS4, which carries no names, and a route marked
`dns: system` opt out.

`fps egress NAME` fetches the address *through* the route; `fps egress NAME
--browser SESSION` asks the running browser instead and collects ICE candidates,
which is the evidence that the page really exits there and no LAN address rides
along. Both compare against the address recorded when the route was probed
(`match`, `changed`, `dead`, `unverified`, `direct`) and exit non-zero on a
mismatch.

### 5.7 What the System / VPN route means

The **System / VPN** route is OS-owned. The tunnel itself belongs to the
operating system: this route choice leaves it in charge, so whatever the OS and
any VPN client do then applies.

The popup says *follows your OS route*, which is exactly what the route does.

**Proxy server** and **Direct** are real routes:

- the launcher passes `--proxy-server` for a proxy;
- the launcher passes `--no-proxy-server` for direct;
- the end-to-end test observes Chrome using each route, including SOCKS5 against
  a local SOCKS5 listener.

### 5.8 How edits are stored

The extension stores your edits as a small patch in `chrome.storage.local`. The
patch sits on top of the generated persona. When you run `fps gen` again, your
edits still apply. **Reset this device** removes the patch.

**Workspace JSON** exports personas, imported personas, overrides, pins, the
active selection and settings in one versioned, credential-free file. Import
offers **Merge** or **Replace**; malformed or newer workspace versions are
rejected before state changes. **Clear local data** removes edits, pins,
imports and workspace state while leaving the generated personas and the
SQLite store schema untouched.

Proxy usernames and passwords are masked in the editor. They stay in the local
store or extension storage and are deliberately excluded from extension
mirrors, single-persona exports and workspaces. The local SQLite store and
workspace state are created owner-only (`0700` directories, `0600` files).
**Forget credentials** removes them from the current persona; save to write that
change.

Saving writes storage once. The service worker applies the change. If you close
the popup during a save, the extension does not end up half-applied. The active
slot, overrides, pins and imports live in `chrome.storage.local`, so they survive
a popup close, leaving the editor, and a browser restart with the same profile.

### 5.9 What the extension covers

The extension applies the JavaScript surface, the request headers, the proxy
route and the WebRTC policy from your everyday profile:

- JavaScript values, headers (`User-Agent`, `Accept-Language`, and `sec-ch-ua*`
  for a Chromium persona; those hint headers are removed for a Safari or Firefox
  persona), screen, hardware, WebGL, seeded canvas/audio noise, locale and
  timezone;
- the proxy route and the WebRTC leak guard, which removes every page-side
  candidate that carries an address -- public or private, IPv4 or IPv6 -- while
  keeping relay candidates, and asks Chrome for the non-proxied-UDP policy;
- one active persona per browser profile, which is what keeps every tab on one
  device; a second Chrome profile gives you a second persona at the same time.

For TLS and JA3/JA4 use `fps launch --tls`, which applies the same persona and
sets the ClientHello through the local bridge. Proxy credentials live in the
extension profile, masked in readouts and excluded from every export. The
Verify control on the advanced page shows the exact
`fps verify --extension --name NAME` command to run in a terminal, where Chrome
can start.

See [`docs/ui-council.md`](docs/ui-council.md) for every control's exact scope
and the rejected alternatives.

## 6. Use the launcher

```bash
fps launch chrome-windows-0000
```

The launcher does four things:

1. It starts Chrome with a temporary profile.
2. It loads the extension.
3. It applies the persona through the DevTools Protocol:
   - `Emulation.setUserAgentOverride` with `userAgentMetadata`;
   - `Emulation.setTimezoneOverride` and `setLocaleOverride`;
   - `setDeviceMetricsOverride`;
   - `Page.addScriptToEvaluateOnNewDocument`, so the patch runs before the first
     page script.
4. It deletes the temporary profile when Chrome closes.

Examples:

```bash
fps launch --dry-run chrome-mac-0003     # show the command without starting
fps launch --headless --url https://example.com
```

Set `FPSPOOF_CHROME=/path/to/binary` to choose a browser. For Brave:

```bash
FPSPOOF_CHROME="/path/to/Brave Browser" fps launch chrome-windows-0000
```

## 7. Compare the extension and the launcher

| Capability | Extension only | `fps launch` |
| --- | --- | --- |
| `navigator.*`, `screen.*`, `plugins` | yes | yes |
| WebGL vendor and renderer | yes | yes |
| Stable canvas and audio noise | yes | yes |
| `Intl`/`Date` timezone, getTimezoneOffset, local date getters | yes | yes |
| Worker and frame contexts | dedicated/shared workers and about:blank/srcdoc frames | dedicated/shared workers and about:blank/srcdoc frames |
| `navigator.userAgentData` in JavaScript | yes; absent for a Safari or Firefox persona | yes |
| HTTP `User-Agent` header | yes (DNR) | yes (CDP) |
| HTTP client hint headers | yes (DNR); removed for a Safari or Firefox persona | yes (CDP) for the identity headers; removed with the extension mounted |
| `Accept-Language` header | best effort | yes |
| Patch runs before the first page script | yes (`document_start`) | yes |
| TLS, JA3/JA4 fingerprint | with `fps launch --tls --extension` | optional local uTLS bridge (`--tls`) |
| WebRTC address leak | every candidate that carries an address is filtered; relay kept | same, in `fps launch` and `fps browse` |
| `navigator.geolocation` | yes (the zone's city) | yes |
| `navigator.connection`, `screen.orientation` | yes | yes |
| Public IP and reverse DNS | via the persona's proxy route | via the persona's proxy route |
| Font enumeration | native browser fonts | native browser fonts |

TLS is created below the extension boundary, so the ClientHello is changed by
the optional `fps launch --tls` bridge rather than by a header rule, and the
same command still applies the persona. HTTP/2 settings are their own signal.
Section 11.3 covers the bridge.

## 8. Check that it works

The launcher is also a test harness. It starts a real browser, applies a
persona, serves a local probe page, and compares what the browser reports with
what the persona says.

```bash
fps verify                                  # headless, launcher only
fps verify --headful                        # real window
fps verify --headful --extension            # real window plus the extension
fps verify --browser safari --platform mac --json
```

Each check reads a live value from the browser. A local HTTP server captures the
`User-Agent` and `sec-ch-ua` headers. For a persona whose engine sends no client
hints — Safari, Firefox — the page opts in with `Accept-CH` and the run proves
that no hint header arrives at all, rather than accepting an empty one. The
launcher's CDP path can drop the identity headers but not the set a page opts
in to, because Chrome has no switch for those; the extension's declarative rules
remove them, and a launcher-only run names the headers that survive. Canvas is
checked twice, then again after a reload. A second persona is launched to prove that the noise differs between
identities. Audio is checked the same way. The resolved `Intl` locale is also
compared.

Two fields can each match the persona and still describe a device no engine
produces, which is the class of inconsistency FP-Inconsistent (ACM IMC 2025)
scores. So the same run applies five cross-field rules to what the browser
reported, and a contradiction fails the run by name:

| Rule | What it reads |
| --- | --- |
| `ua/platform pair` | the OS named in the user agent against `navigator.platform` |
| `touch points` | five on an iPhone or iPad, at least one on Android, none on a Mac |
| `plugin family` | desktop Chromium presents its plugin list with the PDF viewer, and `pdfViewerEnabled` agrees with it |
| `screen frame` | `screen.avail*` inside the screen, and on desktop the viewport inside its window |
| `device memory rung` | `deviceMemory` is a rung the persona's own browser version reports, and present where that engine always reports one |

The memory rung lives in `fpr/device_memory.py`, which the generator, the
editor's memory control, the reconciler and the verification rule all read, so a
persona cannot be generated, authored or repaired into a reading the engine
never emits.

### 8.1 Verified results

Measured on Chrome 156 on macOS on 2026-11-02. The full gate ran from a clean
store with `fps gen --all`, then every command below ran once without a break.
There were no skips.

| Check | Command | Result |
| --- | --- | --- |
| Headless, launcher | `fps verify` | **31/31** |
| Headless, extension mounted | `fps verify --extension` | **30/30** |
| Generator across the matrix | `fps gen --all` / `fps validate` | **15/15 valid** |
| Proxy egress, local listener | `pytest tests/test_egress.py` | **2 passed** |
| SOCKS5 egress and authenticated relay | `pytest tests/test_socks.py` | **3 passed** |
| Loopback SOCKS relay | `pytest tests/test_socks_relay.py` | **2 passed** |
| Tunnel detection and egress | `pytest tests/test_vpn_egress.py` | **8 passed** |
| Route pool claiming | `pytest tests/test_proxypool.py` | **13 passed** |
| Route measurement and ICE leaks | `pytest tests/test_egress_route.py` | **13 passed** |
| Chrome / Windows persona | `fps verify --browser chrome --platform windows` | **31/31** |
| Edge / Linux persona | `fps verify --browser edge --platform linux` | **31/31** |
| Brave extension, windows persona | `FPSPOOF_CHROME=… fps verify --extension --name chrome-windows-0000` | **30/30** |
| Brave launcher, windows persona | `FPSPOOF_CHROME=… fps verify --browser chrome --platform windows` | **31/31** |
| Extension, chrome-windows-0000 | `fps verify --extension --name chrome-windows-0000` | **30/30** |
| Extension, edge-linux-0000 | `fps verify --extension --name edge-linux-0000` | **30/30** |
| Cross-context, frames + workers | `python -m launcher.cross_context` | **233/233 ×2, 0 mismatches** |
| Live export, import, re-export | `python tools/live_roundtrip.py` | **0 field differences** |
| Popup to launcher, all routes | `python tools/gui_roundtrip.py` | **31/31**, HTTP proxy, SOCKS5, and direct routes observed |
| Full suite, clean store | `pytest -q` | **241 passed**, no skips |
| Wheel in a fresh venv | `pip install` wheel; `fps gen --all` through `fps export` | **15/15 valid**, 30/30 Chrome checks |
| Sdist in a fresh venv | `pip install` sdist; `fps gen --all` through `fps export` | **15/15 valid**, 30/30 Chrome checks |
| Headful, launcher | `fps verify --headful` | **31/31** |
| Safari / macOS and iOS | `fps verify --browser safari --platform mac` / `ios` | **29/29** each |

Safari personas send no client hints. That is correct for Safari, so those
checks expect no hint headers.

### 8.2 What the browser reported

The popup was driven through its real controls: the shipped screen tune, city,
route, and Save. The launcher then started Chrome with the saved persona.
Chrome reported:

```
language(s)             de-DE,de,en
Intl timezone           Asia/Tokyo
Intl resolved locale    de-DE
screen                  3840×2160, available 3840×2135
pixel ratio             1.5
cores / memory          10 / 8
WebGL vendor            Google Inc. (Apple)
WebGL renderer          ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)
canvas hash             3443567121
audio hash              1457023060
geolocation             35.6895, 139.6917
```

All 31 comparisons passed.

The 2026-11-04 popup-tune run selected the 3840×2160 @1.5× choice from the
shipped `fps gen --all` mirror. No workspace preset was injected: the popup's
screen control offered at least two same-platform choices from the committed
personas. The copied command was
`fps verify --extension --name chrome-mac-0000`.

### 8.3 Route checks

The same run proved the routes with local listeners:

- **Proxy server**: the proxy received
  `GET http://gui.fpspoof.test:PORT/` in absolute form, with the persona's
  `User-Agent`. The page came back from the proxy.
- **Direct**: the origin server received the request. The proxy received none.
- **SOCKS5**: Chrome completed a real SOCKS5 CONNECT through a local listener.
  The listener saw the requested host and port. The origin received the
  persona's `User-Agent`, and the page came back through the tunnel.
- **System / VPN**: the launcher added no routing flag, so the operating
  system's route carried the request -- the popup's *follows your OS route*.

The popup also saved the SOCKS5 choice, switched away to direct, and restored
SOCKS5. The restored route had the chosen scheme, the same host and port, and no
username or password.

### 8.4 The extension run also proves `document_start`

The probe page records `navigator.userAgent` in the first inline script in
`<head>`. In the extension run, that value is already the persona's. A patch
that ran later could not win that race.

### 8.5 Timing to know

`src/persona.js` holds the persona from the last `fps gen` and runs at
`document_start`.

If you choose a different persona in the **popup**, the service worker applies
it when the page commits. Reload once after switching if a page's earliest
inline scripts matter. To make a persona apply before every first script, make
it the stored default with `fps gen`.

### 8.6 What each harness measures

`fps verify` checks the values that `launcher/launch.py` applies, read back from
a live page and from the wire. Third-party scoring services are outside any
local check, so the audit below measures the surface itself: descriptor shape,
canvas and audio behaviour, and realm agreement. TLS is measured by the `--tls`
bridge's own test, described in Section 11.3.

The cross-context probe (`python -m launcher.cross_context`) is the separate
coherence check. It deliberately leaves CDP's timezone override off, so the
shipped JavaScript `Date`/`Intl` patch is what gets measured. It mounts the
extension, applies the same persona through CDP and extension storage, and
compares the top frame, same-origin and cross-origin
frames, `about:blank`, `srcdoc`, a dedicated worker, and a shared worker. It
reads the actual request headers on the wire, including `User-Agent`,
`Sec-CH-UA`, platform, mobile, and `Accept-Language`. It reads the plugin array,
its names and `pdfViewerEnabled` too, which are the content script's
replacement rather than the engine's own list. The worker header path
depends on the extension's DNR rules; a worker's request headers are the DNR
rules' work, not the JavaScript patch's.

The guarantee covers document frames and dedicated/shared workers. A page's own
service worker runs in its own scope, outside a content script's reach. In
workers the bootstrap is a blob URL, so module workers and absolute imports are
the forms that resolve as written; a relative `importScripts()` resolves from
the blob.

### The fingerprint surface, scored

`fps verify` answers "does the persona reach the page".
`python tools/stealth_probe.py` answers the harder question: does the patch leave
a trace a detector can read?

It measures every fact twice in the same browser, once with the persona and once
without, and scores four groups:

- **shape** -- own keys, accessor placement, function name, arity and
  constructibility for every patched member;
- **canvas** -- a repeated read must agree, a cleared canvas must stay
  transparent, a 2x2 solid draw and a 2x2 two-colour draw must keep the engine's
  own pixels, and a content draw must actually carry the persona's canvas seed;
- **audio** -- the same graph rendered twice must sum identically, a rendered
  graph must carry the persona's audio seed, `getChannelData` must keep
  returning the same array and `copyFromChannel` must agree with it, and silence
  must render exact zeros;
- **realm** -- a same-origin iframe and a worker must report the page's
  `userAgent`, `platform`, `languages`, `hardwareConcurrency`, `deviceMemory`,
  `webdriver` and client hints.

A trap the stock browser also fails is reported but not blamed on the patch, so
the audit never claims a regression the browser itself causes. Each run is saved
to `artifacts/stealth/`, and `--diff` compares it with the previous one:

```bash
python tools/stealth_probe.py --save artifacts/stealth --diff
python tools/stealth_probe.py --name chrome-windows-0000 --json
```

`tools/ci.py` runs the probe before the release build when a Chromium-family
browser is installed, and says so out loud when there is none.

### Let an agent browse

An agent asked to go and do something needs a browser it can look at and act in,
not one page fetched and thrown away. A browsing session is a real Chrome,
headful by default, with the persona applied before the first navigation:

```bash
fps browse open --persona chrome-mac-0000 --url https://example.com
fps browse open --fresh --browser chrome --platform mac --url https://example.com
                             # draw, score and store a persona in the same command
fps browse snapshot          # text, elements and refs, plus any block it met
fps browse find "sign in"    # refs whose label, value or href contains the text
fps browse click e4
fps browse type e2 "search terms" --submit
fps browse select e5 "Germany"
fps browse back
fps browse read
fps browse restart         # new keeper for this session; the browser and its tabs stay
fps browse watch           # block until the keeper holds the persona; exits 1 if it never does
fps browse supervise       # replace keepers that die or wedge, and reopen a dead browser
                           #   a reopen's `previous` warning is in its events and summary
fps browse endings         # the last endings this session recorded, and how many cost writes
fps browse solve           # click a widget's own checkbox or hold its slider; with
                           #   FPS_CAPTCHA_KEY an image grid goes to a service
fps browse wipe            # drop cookies, storage, service workers and cache per origin
fps browse evade           # a 403/429: same device and jar, another exit, retry the page
fps browse stream          # list the page's m3u8/mpd/mp4 requests
                           #   --play starts the first in mpv/ffplay/vlc via the route
fps browse swap            # throw the profile away, move to an unused device, reopen
fps browse close           # close the browser; it writes its profile on the way out
                           #   --timeout SECONDS waits that long before any signal
fps autostart install      # keep the supervisor at login (launchd / user systemd)
```

Chrome and one small keeper process stay running: nothing listens beyond
loopback, and there is no protocol version to maintain. Each command attaches,
does one thing and exits, so an agent loops on ordinary shell calls. The keeper
is what makes the persona outlive the command. Emulation belongs to the session
that sent it, so when a command's socket closed the page went back to the stock
browser: a fingerprint check on a timer, a worker started late, or a promise that
resolved afterwards was measured as stock Chrome. `fps browse open` starts the
keeper and waits for its first reading, so the session is not handed over on the
stock browser; the keeper re-applies the persona whenever the page drifts from
the reading it took after its last apply -- user agent, timezone, screen, viewport and pixel
ratio -- so a cleared metrics override comes back the same way a lost user agent
used to, and `fps browse close` stops it by asking Chrome to close, which is when it
writes cookies and storage to the profile; only a browser that will not close is
signalled, and a browser that survives both keeps its session record rather than
being orphaned under a deleted name. `fps browse close --timeout SECONDS` sets how
long that wait is, for a browser slow to write a large profile. Each close and each
death records how that browser ended, keeping the last five, so the next
`fps browse open` reports a `previous` block when the ending cost writes:
`ended_with: sigterm` or `sigkill` for a browser that had to be signalled, and
`ended_with: no close` when the session record was still on disk because nothing
closed that browser at all. Both carry `writes_at_risk`, a `note`, and `recent` --
the kept endings and how many of them cost writes -- so a session killed again and
again reads as a pattern rather than one incident, and an agent can start from a
fresh profile instead of redoing the same login. `fps browse supervise` reports
the same block in the event that reopened a dead browser, and in its summary under
`previous`, so an unattended run does not hide that the profile it reopened on may
be missing writes. `fps browse endings` prints that history for one session and
reports a dead browser's unread record as `unreported` without consuming it, so
asking about a session does not cost the warning the next open would give.
`fps browse state` reports whether that
keeper is running and what it last applied, so a session whose pages are not the
persona is visible without reading its log; it carries each session's `recent`
endings and names the sessions whose kept endings cost writes twice or more under
`costing_writes`, so a profile that keeps losing cookies is visible without
reopening it. Its exit status still speaks only for the keepers. `fps browse restart` replaces a keeper
that died or never applied against the same browser and tab, so a wedged session
is recovered without losing its pages; `fps browse state` exits non-zero and
names the session when a running keeper reports an error. `fps browse watch`
blocks until that reading is clean, so a script starts work on a page that is the
persona instead of sleeping and hoping, and `fps browse supervise` runs the same
check as a loop: it replaces a keeper that died or stayed wedged, and touches
nothing else in the session; when the browser itself has died it opens the
session again on its own profile and its last URL -- the profile is the same one,
so what Chrome had already written to it is still there, while the tabs are not
restored. Commands then attach
and act without applying a second copy, because Chrome allows one locale
override at a time. A challenge page
comes back named with the vendor that served it and what the honest next move
is -- `fps browse solve` clicks the widget's checkbox with a real pointer, holds
a PerimeterX or DataDome slider, and calls a solving service for an image grid
when a key is present. `fps browse wait --until free` remains for the ones a
person clears by hand.

A session sizes its window to the persona's screen, so the viewport it emulates
fits the window a page can measure. Whether that held is one call away:

```bash
fps browse eval "JSON.stringify({prelude: typeof window.__FPS_PERSONA__, avail: [screen.availWidth, screen.availHeight], inner: [innerWidth, innerHeight], outer: [outerWidth, outerHeight]})"
```

`prelude` has to be `"object"`: `"undefined"` means the page is the stock browser.
The same check on `https://bot.sannysoft.com`, `https://browserleaks.com/client-hints`
and `https://abrahamjuliot.github.io/creepjs/` shows the persona the way a
detector reads it, and [`skill/facet/SKILL.md`](skill/facet/SKILL.md) lists what
good looks like on each.

### Work with an AI

There is no server to run. A skill tells an agent how to work here, and one
command tells it where the work stands:

```bash
fps brief          # mission, done gates, last audit score and its failing rows
fps brief --json   # the same, for a script
```

The skill is [`skill/facet/SKILL.md`](skill/facet/SKILL.md): copy that folder into
your agent's skills directory. It tells the agent to read the brief, take a
failing audit row as the specification, change one thing, and re-run
`python tools/stealth_probe.py --diff`. Every step is a shell command, so a
result can be reproduced by hand and nothing stays running between calls. The
standing plan and done criteria are in [`docs/MISSION.md`](docs/MISSION.md).

## 9. Commands

| Command | What it does |
| --- | --- |
| `fps gen` | Create and store personas. Options: `--all`, `-n`, `-b`, `-p`, `--seed`. |
| `fps roll` | Create one new identity and check it before storing. |
| `fps list` | List stored personas. |
| `fps --version` | Print the installed version. |
| `fps show NAME` | Show one persona in detail. |
| `fps validate [NAME]` | Re-run consistency and entropy checks. |
| `fps stats` | Show entropy and persona spread. |
| `fps export --out FILE` | Write a JSON bundle for another machine. Credentials are excluded. |
| `fps workspace export --out FILE` | Write a versioned, credential-free workspace (personas, imports, overrides, pins, active state and settings). |
| `fps workspace import FILE --mode merge` | Merge a workspace (or `--mode replace`), then refresh the extension mirror and make the workspace's active persona its default. |
| `fps delete NAME` | Delete a persona. |
| `fps launch [NAME]` | Start a browser with the persona applied. Add `--tls` for the local uTLS bridge. |
| `fps relay NAME` | Run a no-auth loopback SOCKS5 relay for an authenticated persona. |
| `fps verify` | Run the live browser checks. |
| `fps brief` | Print the mission, done gates and current audit state. |
| `fps geo [ZONE]` | Show the city and coordinates for a timezone. |
| `fps geo --lat L --lon N` | Find the nearest catalog city. |
| `fps proxy NAME --url URL` | Attach a proxy, for example `http://user:pass@host:8080` or `socks5://user:pass@host:1080`. |
| `fps proxy NAME --system` | Follow the operating system route. |
| `fps proxy NAME --direct` | Ignore the system proxy. |
| `fps proxy NAME --host H --port P` | Set the proxy field by field. |
| `fps proxy NAME --clear` | Remove the proxy. |
| `fps pool add URL...` | Add provider URLs to the route pool; each is probed and dead ones stay out. |
| `fps pool list` / `check` | Show the pool with holders, or probe every entry again. |
| `fps pool assign NAME...\|--all` | Claim a free route for stored personas. |
| `fps pool remove URL` / `clear` | Drop entries. |
| `fps pool clear-blocks` | Forget the per-host 30-minute route cooldowns. |
| `fps egress NAME` | Compare the observed public IP and city with the persona; `--browser SESSION` reads the live page and ICE candidates, `--direct` measures the host. |
| `fps vpn` | Show what local VPN clients and tunnel interfaces report. |
| `fps vpn --sync` | Write that view to `extension/data/vpn.json` for the unpacked UI. This local-only file contains machine-specific interface names, is ignored by git, and is excluded from release packages. |
| `fps agent URL...` | Fetch URLs with an automated client: declared user agent, `robots.txt`, per-host spacing, `Retry-After` backoff, `ETag` revalidation, and block detection. `--persona NAME` sends a stored persona's headers and proxy route; `--render` runs the page in a real browser carrying that persona, and `--evade` retries a 403/429 on the next free route. Details in [`docs/agent-browsing.md`](docs/agent-browsing.md). |
| `fps browse ...` | Drive a persona browser as an agent: `open`, `go`, `snapshot`, `find`, `click`, `type`, `select`, `back`, `key`, `scroll`, `read`, `eval`, `shot`, `wait`, `close`. The browser stays up between commands; each command attaches, acts and exits. A block page is reported with the vendor that served it; `go --evade` (`evade`) moves a 403/429 to another exit instead of retrying the same one. Details in [`docs/agent-browsing.md`](docs/agent-browsing.md). |
| `fps verify --extension --name NAME` | Load the extension and check that persona. |
| `fps diff A B` | Compare two personas field by field. |
| `fps extension` | Print the extension path. Add `--sync` to refresh personas. |

Most commands accept `--json` when a machine-readable result makes sense.

## 10. How personas stay consistent

**Noise is stable, not random.** Reading the same canvas twice must return the
same bytes. A real GPU is deterministic. Random noise on every call is itself a
signal. Canvas and audio noise come from seeds in the persona. They stay the
same across reads, reloads, and browser restarts.

**Patched getters look native.** They convert to
`function () { [native code] }`. A getter that shows JavaScript source is a
common anti-detect tell.

**One rule table drives generation and validation.** The rules come from
`data/browsers.json`. Generation and validation cannot disagree about what
"valid" means.

## 11. Location and network

### 11.1 City, timezone, and coordinates

A persona also has a place. `navigator.geolocation` returns the coordinates of
the persona's timezone city. A permission query for geolocation reports
`granted`, because Chrome does not return a position without permission.

The timezone is the authority:

```bash
fps geo Europe/Berlin                 # Berlin, 52.5200, 13.4050
fps geo --lat 48.86 --lon 2.35        # Europe/Paris
```

Coordinates more than 250 km from the persona's timezone city produce a
warning. You see the warning in `fps validate`, in the editor's coherence list,
and in the test suite. A Tokyo latitude with a Berlin timezone is a
contradiction that a server can read. You can still edit either value. The
warning tells you that the device is now unusual.

### 11.2 Proxy routes

Egress travels the route you choose: the persona's proxy, or the operating
system route. A proxy you control is the change this tool makes for you.

```bash
# An HTTP proxy can take credentials.
fps proxy chrome-windows-0000 --url 'http://user:pass@proxy.example:8080'

# A SOCKS5 provider with credentials: the launcher wraps it in a local relay.
fps proxy chrome-windows-0000 --url 'socks5://user:pass@proxy.example:1080'
fps launch chrome-windows-0000     # relay is automatic
fps relay chrome-windows-0000      # for the extension, keep this running

# Or set the fields one by one.
fps proxy chrome-windows-0000 --scheme http --host 127.0.0.1 --port 8080

# Other routes.
fps proxy chrome-windows-0000 --system   # follow the OS, so an OS VPN applies
fps proxy chrome-windows-0000 --direct   # ignore the system proxy
fps proxy chrome-windows-0000 --clear    # remove our proxy
```

The editor offers the same three routes and a **Provider URL** field. Paste
`scheme://user:pass@host:1080`, and it fills the fields. The popup's short form
also has a scheme selector: `http`, `https`, `socks4`, or `socks5`.

To rotate exits instead of wiring one persona by hand, fill the pool:

```bash
fps pool add 'http://user:pass@a.proxy.example:8080' 'socks5://user:pass@b.proxy.example:1080'
fps pool list                       # display form, probe state, holder
fps pool check                      # probe again; a moved IP is `changed`
fps pool assign --all               # give route-less personas a free exit
fps pool remove URL                 # drop an entry
```

`fps pool add` probes before storing: a route that does not answer stays out of
circulation unless `--keep-dead` keeps it. Claiming prefers a route in the
persona's country, then any verified one, never an entry another persona holds
and never the one passed as the old exit. With the pool spent, `swap` keeps the
old IP and says so rather than dropping to the host's real address.

Verify the route that was actually applied:

```bash
fps egress NAME                     # fetch through the persona's route
fps egress NAME --browser SESSION   # read it from the live page, collect ICE
fps egress NAME --direct            # the host's own address, for comparison
```

A `route` check proves the provider works; only the `--browser` check proves the
page exits there and shows whether a private ICE candidate leaks the LAN. Both
read the exit IP recorded at probe time and report a drift as `changed`.

In the extension, a proxy uses `chrome.proxy.settings` in `fixed_servers` mode.
With the WebRTC leak guard on, it also sets `webRTCIPHandlingPolicy` to
`disable_non_proxied_udp`, so non-proxied UDP cannot carry the real address
around the proxy. **Off** leaves Chrome's default policy. STUN reports what the
network sees. For HTTP and HTTPS proxies,
credentials are answered only for proxy challenges (`isProxy`). A site's own
`401` response never receives them. Chrome's proxy stack takes no SOCKS credentials, so the SOCKS options carry
none; `fps relay NAME` supplies them upstream.

The launcher applies the same route and accepts the same URL forms:

```bash
fps launch chrome-windows-0000                         # persona's proxy
fps launch --proxy 'socks5://proxy.example:1080'       # one-off override
```

Proxy passwords are stored in the extension profile in plain text because Chrome
needs them for proxy authentication. The local database and workspace state are
owner-only (`0600` files inside `0700` directories). Use a dedicated proxy
account. The proxy provider can see the traffic it carries.

### 11.3 The optional local TLS bridge

TLS is created below the extension boundary, so the ClientHello is set through a
different path: `fps launch --tls` routes through
[`ja3proxy`](https://github.com/LyleMi/ja3proxy), an MIT-licensed local proxy
that uses the Go `uTLS` library to make the upstream TLS ClientHello. This is the
code path in this repository that changes JA3/JA4, and it applies the same
persona as every other launch.

Install the external bridge once (Go 1.26.5 or newer):

```bash
go install github.com/LyleMi/ja3proxy/cmd/ja3proxy@latest
export PATH="$(go env GOPATH)/bin:$PATH"
```

The launcher finds `ja3proxy` on `PATH`, in `~/go/bin`, in
`~/.fp-spoof/bin`, or through `FPSPOOF_JA3PROXY`. Then:

```bash
fps launch --tls chrome-windows-0000
fps launch --tls --tls-fingerprint chrome@131 chrome-windows-0000
```

What happens:

- `ja3proxy` listens only on loopback and terminates TLS with a temporary CA.
- The launcher computes the SPKI pin of the bridge leaf certificate and passes
  `--ignore-certificate-errors-spki-list` to Chrome. The exception is scoped to
  that leaf; Chrome's normal certificate checks stay on for other sites.
- QUIC is disabled, because HTTP/3 would bypass the proxy. WebRTC's
  non-proxied UDP is disabled when the persona's guard is on; **Off** leaves it
  unfiltered.
- Chrome/Edge personas use the `chrome@131` uTLS profile. Safari uses
  `safari@16.0`, and iOS uses `ios@14`. `--tls-fingerprint` overrides the
  profile.
- An unauthenticated SOCKS5 or HTTP proxy is passed to `ja3proxy` as the
  upstream. An authenticated SOCKS5 upstream is wrapped in the same loopback
  no-auth relay the launcher uses, so the password never appears in the
  `ja3proxy` process arguments. An authenticated HTTP upstream is refused for
  the TLS bridge because `ja3proxy` accepts only a URL argument; use an
  unauthenticated upstream or authenticated SOCKS5 instead.

The bridge terminates TLS on the machine running it and `ja3proxy` does not
verify the upstream certificate, so run it where you control both ends. It is
opt-in: `--tls` is what starts it. The uTLS presets track the installed Chrome
release on their own schedule, and HTTP/2 settings stay Chrome's own signal.

### 11.4 VPNs

VPNs belong to the operating system, and **System / VPN** is how a persona uses
one: the control removes this project's proxy, and Chrome then follows whatever
route the OS uses, including a VPN tunnel. Start, stop and verify the tunnel in
the VPN client you already run.

`fps vpn` reports what local clients say about themselves:

- Mullvad and Tailscale through their JSON output;
- NordVPN and Proton through their status line;
- WireGuard through the interfaces it lists;
- the tunnel interfaces the operating system exposes.

Tailscale is reported as `mesh` when it runs without an exit node. A mesh
network that is up is not a tunnel that carries your traffic.

```bash
fps vpn                 # who is installed, and what each client reports
fps vpn --sync          # publish that view to the editor
fps egress chrome-windows-0000   # observed IP compared with the persona
```

`fps egress` asks ipinfo.io for your public IP once, when you run it. It
compares the returned city with the persona's coordinates, prints the distance,
and says clearly when a persona without a proxy is using the OS egress rather than a proxy.
The request goes to a third party. That is why it is opt-in. `--endpoint`
accepts another compatible JSON service, including one you host.

### 11.5 WebRTC and connection values

`navigator.connection` (`effectiveType`, `downlink`, `rtt`, `saveData`) and
`screen.orientation` follow the persona. With the default WebRTC guard, every
ICE candidate that carries an address -- a public IPv4 or IPv6 literal, a
private address, or a `.local` name -- is filtered out of `RTCPeerConnection`,
so no candidate reaching page script names this machine. Relay candidates are
kept: their address is the relay's. **Off** disables that page-side filter.

Chrome 156 ignores `--force-webrtc-ip-handling-policy` when no enterprise policy
source supplies the value -- a gather with the switch on the command line and a
gather without it returned the same candidates -- so the page-side filter is
what removes them. What the guard cannot change is the STUN request leaving the
machine: a server that receives it learns the egress address, which is what the
route is for.

## 12. Signals and where they come from

Every signal a site can read comes from somewhere. This section names the source
and the path that sets it, so a persona's story can be checked end to end.

| Signal | Comes from | Path that sets it |
| --- | --- | --- |
| JavaScript values, headers, screen, hardware, WebGL, canvas/audio noise, locale, timezone | the persona | extension, `fps launch`, `fps browse` |
| Proxy route | the persona's proxy, or the OS route including a VPN | popup and editor, `fps proxy`, `fps relay` |
| WebRTC candidates that carry an address | the WebRTC guard | popup and editor, and `patch.js` in every launcher path |
| Public IP, reverse DNS, ISP metadata | the route the packets take | proxy or OS VPN; `fps egress` reads what a site sees |
| TLS ClientHello (JA3/JA4) | the local bridge, when it runs | `fps launch --tls` |
| HTTP/2 settings, TCP, installed browser version | Chrome itself | the installed browser |
| Fonts, `BatteryManager`, GPU timing | the host machine | the host machine |
| A page's own service worker, shared worker | the persona, GPU included | a content script cannot enter one; the launcher holds each worker at its first line, applies the persona and resumes it |

- **WebRTC:** the guard removes every candidate that carries an address, public
  or private, and keeps relay candidates. The browser-level switch does nothing
  on an unmanaged Chrome 156, so the page-side filter is what removes them; the
  STUN request itself still leaves the machine, and whoever receives it learns
  the egress address.
- **Public IP, reverse DNS and ISP metadata follow the route.** Set it on the
  persona (`fps proxy NAME --url ...`), run `fps relay NAME` for a credentialed
  SOCKS5 upstream, or pick **System / VPN** to use an OS tunnel.
- **What the egress tests prove:** `tests/test_egress.py` starts a local HTTP
  proxy. It launches Chrome with the extension and a persona that points at the
  proxy. It observes the request arrive at the proxy, including a request for a
  host that cannot resolve. It reads the applied `fixed_servers` setting and the
  WebRTC policy from the extension's service worker. It also proves the
  negative case: a persona with no proxy never contacts the listener and leaves
  the policy at `default`.
- **What the SOCKS5 tests prove:** `tests/test_socks.py` starts a local,
  dependency-free SOCKS5 listener. It drives the launcher flag, the extension's
  `chrome.proxy` path, and an authenticated upstream through the loopback relay.
  The listener records the CONNECT target and authentication, the origin
  receives the persona's `User-Agent`, and the page comes back through the
  tunnel. `tests/test_socks_relay.py` covers the relay without a browser.
- **The egress tests use local listeners.** A real third-party proxy, a
  third-party SOCKS proxy, UDP payloads, a headful variant and anything below
  HTTP are outside their scope; `fps egress NAME` observes a real provider.
- **Authenticated SOCKS5** runs through a loopback relay: the launcher starts
  one automatically for a SOCKS5 persona with a username, and `fps relay NAME`
  keeps one up for the extension. Chrome's proxy API has no SOCKS credential
  field, so the relay carries the authentication upstream.
- **The TLS bridge is optional and external.** It needs `ja3proxy`, `openssl`
  and Go. It terminates TLS locally, so run it where you control both ends, and
  its upstream certificate is not verified. An authenticated HTTP upstream goes
  through SOCKS5 instead, because a password in `ja3proxy`'s arguments would be
  visible to the process list.
- **A VPN is the operating system's job.** `system` mode follows the OS route;
  the VPN client starts and reports the tunnel, and `fps egress` observes the
  address a site receives.
- **`fps vpn --sync` writes local interface names** to
  `extension/data/vpn.json`. The file is git-ignored and excluded from releases.
- **`fps vpn` reads clients that expose a command-line tool on `PATH`**, plus
  the interfaces the OS lists. A GUI-only client is covered by `fps egress`,
  which observes the address a site receives from a third-party lookup you opt
  into.
- **`fps agent --persona` matches the request layer:** the persona's headers
  and route, with the client's own transport. `--render` and `fps browse` put
  the whole page in Chrome, so TLS, HTTP/2 and connection reuse come from the
  browser too.
- **Fonts, `BatteryManager` and `getBattery()`** come from the host machine.
- **Date formatting and local date getters follow the persona:** `toString`,
  `toDateString`, `toTimeString`, `toLocale*`, `getFullYear` through
  `getMilliseconds`, `getTimezoneOffset`, and `Intl`. Local setters such as
  `setHours` interpret their argument in the host zone, which a page that
  mutates and re-reads a date can observe.
- **Service workers** run in their own scope, outside a content script:
  document frames and dedicated/shared workers receive the persona.
- **Worker imports** use a blob bootstrap, so module workers and absolute
  `importScripts()` URLs resolve as written; a relative import resolves from the
  blob.
- **Extension mounting** uses `Extensions.loadUnpacked` over CDP, because
  branded Chrome 137 and later ignore `--load-extension`. If that API is
  unavailable, the browser still starts with the persona applied through CDP.
- **Mobile personas** present a mobile device's data in a Chromium browser;
  hover, media queries and input behave as the desktop browser they run in.

## 13. Performance

The original store opened a connection and recreated the schema for every row.
The current store keeps one WAL connection and upserts by name.

Measured with `python tools/bench_store.py` on this machine. The test writes 300
rows to a throwaway database:

```
rows                     300
rows after a second run  300 (names deduped, not duplicated)
journal_mode             wal
```

The command also prints elapsed milliseconds, rows per second, and the speedup.
Those values move with machine load, so this block keeps only the stable facts.
Run `python tools/bench_store.py` to measure the current machine.

Package size, measured with `python tools/bench_package.py`:

```
extension                189.7 KB raw   51.3 KB gzip   19 files
repository total         882.5 KB raw   304.8 KB gzip 109 files
persona mirror           20.1 KB (2% of the total), 15 personas
```

The mirror holds the fifteen personas written by `fps gen --all`: two whole-
persona screen variants for each desktop pair and one iOS persona. It grows
when you store more personas. `tools/slim_extension.py` removes indentation and
blank lines from the shipped scripts. It does not remove any control; the
capability audit still reports zero missing IDs.

A clean-tree wheel and sdist are audited with `python tools/check_dist.py`.
`python tools/check_dist.py --write` refreshes the exact artifact sizes and
SHA-256 digests in [`DIST_ARTIFACTS.md`](DIST_ARTIFACTS.md); that record is
excluded from the distributions, so updating it cannot invalidate its own
hashes. `tools/ci.py` runs the audit without `--write`, because a check should
not rewrite a tracked file. sdists embed file timestamps, so the digests differ
between builds; the record is refreshed when a release is cut.

The project bundles no dependencies. The launcher speaks CDP over a pipe, and
the extension uses plain ES modules.

## 14. GUI coverage audit

`python tools/capability_audit.py` checks that the GUI exposes the product. It
maps each persona field and each command to a control. It exits with an error if
a control ID disappears.

Current output:

- **33 persona, workflow and hand-off areas** mapped;
- **0 missing control IDs**;
- **89 wired controls** in the advanced page.

The Profiles card covers the remaining tasks:

- **Workspace JSON** exports/imports the versioned workspace, with merge or
  replace mode. Credentials are excluded before the file is written.
- **Clear local data** removes edits, pins, imports and workspace state after
  confirmation; generated personas remain.

- **Import JSON** accepts a file or pasted text. It validates with the same
  `check()` the service worker uses, then writes to `chrome.storage.local`.
- **Store stats** shows counts.
- **Diff personas** compares two personas field by field.
- **Delete this persona** removes an imported persona after a second click. A
  baked persona lives in `personas.json`, so the control says so and points to
  `fps delete NAME`.
- **Verify in browser** shows the exact `fps verify` command, so the launch
  happens in a terminal where Chrome can start.

Import, stats, diff, and delete run inside the page.

## 15. Project layout

```
api/          generate and probe entry points, plus the fps CLI
data/         browsers.json, the source of truth for personas
data/geo.json timezone to city coordinates
fix/          consistency checks and deterministic seeds
fpr/          catalog, location loading, generation, entropy
models/       Profile data class and SQLite store
verify/       user-agent parsing and the coherence score
launcher/     CDP-over-pipe client and browser launcher/verifier
extension/    MV3 add-on: manifest, patch.js, service worker, popup
store/        Chrome, Edge, and Brave listing/permission material
tools/        benchmarks, capability audit, store check, live round trips
tests/        pytest suite
```

The database is at `$FPSPOOF_HOME/pools/profiles.db`. The default home is
`~/.fp-spoof`. Set `FPSPOOF_DB` to use a different database file.

An installed wheel or sdist reads `data/browsers.json`, `data/geo.json`, and
its extension template from `<prefix>/share/fp-spoof`. The first command that
needs the extension copies the template into `$FPSPOOF_HOME/extension`; later
`fps gen` runs update that user-owned copy, not the installed package tree.

## 16. Tests

```bash
pytest
```

The suite covers:

- generation for every supported browser and platform pair;
- entropy accounting and validation rules;
- location coherence and proxy validation;
- store idempotency;
- the CLI end to end;
- wheel and sdist asset sets, plus the installed-layout resolver;
- extension assets, including `node --check` on every script;
- a Node harness for `schema.js` and the workspace module;
- workspace merge/replace round-trips and malformed/future-version rejection;
- credential redaction, masking, forget, and export exclusion;
- undo/redo, discard, before-unload and persona-switch guards;
- release zip contents, checksum, changelog/version checks, and a secret scan
  demonstrated against a deliberately planted credential;
- a fake `chrome` harness for the proxy and WebRTC logic;
- a live popup-to-launcher run, including a SOCKS5 route;
- a real-Chrome GUI control run that changes screen, hardware, locale, WebGL,
  noise, randomize scope, and the WebRTC guard, observes the page, and restarts
  the same profile to prove persistence;
- the popup's grouped tune controls, including a same-platform screen preset,
  a copied `fps verify` hand-off, and a deliberately incoherent DPR that is
  visibly refused before Save;
- observed HTTP proxy and SOCKS5 egress;
- the agent path: frame codec, block and widget classification, session
  records, the snapshot script, and an assertion that an attach never enables
  the console domain;
- `fps brief` in text and JSON form.

`tests/test_egress.py` and `tests/test_socks.py` observe a browser's network
egress. They watch real Chrome reach local listeners and read the applied policy
back from the service worker.

`tests/test_vpn_egress.py` needs no browser and no network. It feeds each
client's output shape to the parser and replaces the egress fetch with a
fixture.

`tests/test_socks_relay.py` covers the local relay's RFC 1929 handshake and
failure path. `tests/test_tlsbridge.py` covers profile selection, upstream
credential encoding, and the pinned Chrome flags; the bridge itself was
smoke-tested against a local HTTPS origin with `ja3proxy`.

The egress listeners are per test, not shared. With one shared listener, a
request that Chrome sent after `session.close()` could land in the next test's
measurement window. Each test now gets a fresh port, and the session gets half a
second to close before the assertion reads the listener.

## 17. License

Facet is released under the MIT License. See [`LICENSE`](LICENSE).

The optional TLS bridge uses [`ja3proxy`](https://github.com/LyleMi/ja3proxy),
which is also MIT-licensed. It is installed separately and is not bundled in
this repository.
