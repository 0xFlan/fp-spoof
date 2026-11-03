# Facet UI Council Decision

**Status:** accepted for the 0.4.0 pre-1.0 release

**Product name:** Facet; the repository/distribution remain `fp-spoof` and the
0.4.0 CLI remains `fps`.

**Scope:** the Chrome/Edge extension UI and the hand-off to the `fps` CLI.
**Not in scope:** a layout rewrite in this pass. The copy defects identified
below were corrected; this document still records the decision and the real
control surface so the next UI change has a stable reference.

The council was three distinct reviewer perspectives. They were asked to argue
for a concrete interface, not to agree. Their conflicts are preserved below.
All control claims were checked against `extension/src/options.html`,
`extension/src/options.js`, `extension/src/popup.html`,
`extension/src/popup.js`, `extension/src/schema.js`,
`extension/src/network.js`, `extension/src/background.js`, `api/cli.py`, and
`launcher/launch.py`.

## 1. Council

### Priya — Security & Privacy Reviewer

**Position:** one active persona slot; a small curated set of coherent device
bundles; an explicit Apply; hard-locked platform/UA/hardware bundles; no
per-field editing; no user randomization; no proxy credential store; no IP
field.

Priya argued that independent per-field knobs manufacture devices that do not
exist in the real world, which makes a user *more* identifiable. Her strongest
claims were:

- a Windows persona with a macOS platform, or a desktop screen with a mobile
  user agent, is a detector signal;
- per-visit randomization destroys continuity and is itself unusual;
- a single active slot is the only state the MV3 worker and CDP launcher can
  apply unambiguously;
- an editable IP control would be a lie: the extension can change reported
  values, not the packet's source address;
- WebRTC can still reveal a public address through STUN, so the UI must not say
  "protected";
- TLS/JA3, fonts, and HTTP/2 are below the extension boundary.

She recommended a status-first screen with one persona picker, one Apply
button, read-only locked groups, and an inline verification report. She
explicitly disagreed with Maya's per-field editor, and with any "randomize"
button that can create a mixed persona.

### Maya — End-User UX Reviewer

**Position:** a compact popup for status and frequent actions, plus a full-tab
advanced editor for per-field control; one-click Randomize and scoped shuffles;
location/timezone/locale and egress visible together; no fake IP field.

Maya argued that users need agency over location, timezone, languages, screen,
hardware, WebGL, and deterministic noise because QA and geo-testing require
deliberate combinations. Her strongest claims were:

- a popup is for seconds-scale actions; a full tab is for minutes-scale editing;
- a single curated slot is a good default but a bad ceiling;
- location, timezone, languages, and egress must be presented as a
  relationship, not scattered cards;
- a visible seed is necessary for reproducible canvas/audio behavior;
- hiding all controls makes failures invisible and does not remove the
  underlying states;
- the UI still must not offer an IP input, because the tool cannot change it.

She explicitly disagreed with Priya's "one immutable bundle" position and with
Tomas's minimal-surface position.

### Tomas — Maintainer & Packaging Reviewer

**Position:** one active persona slot, roughly six curated presets, and a
minimal permanent control surface; a three-state noise control instead of
79 knobs; a read-only inspector; no per-site allowlist or multi-slot dashboard
in 0.4.0.

Tomas argued that every persisted field is a schema migration, a validation
case, and a regression test, and that a 79-field editor is expensive to keep
coherent across Chrome changes. His strongest claims were:

- generated presets are cheap to test; hand-edited combinations are not;
- a single slot is the right 0.4.0 state model without per-profile isolation;
- deterministic noise is testable and should be a small control, not a
  free-form noise lab;
- proxy and WebRTC are network features, not identity knobs;
- the project is pre-1.0 and should not ship every possible escape hatch.

He explicitly disagreed with Maya's per-field editor and with Priya's demand
for a fully immutable hardware bundle.

## 2. Where they disagreed, and how it was resolved

| Question | Priya | Maya | Tomas | Decision |
| --- | --- | --- | --- | --- |
| Number of active personas | One, immutable | One default, but editable | One slot, six presets | **One active persona.** Multiple concurrent personas are not offered in 0.4.0; that needs separate browser profiles and launcher isolation, not another dropdown. |
| Per-field editing | No | Yes, full-tab | No in 0.4.0 | **Keep the full-tab editor, but every edit is an override on one selected persona.** The UI marks it `Customised`, validates it, and does not pretend it is a generated persona. This is the implemented 0.4.0 behavior. |
| Randomization | No | Yes | Only deterministic noise | **Reroll/New select whole generated personas; scoped shuffles change named groups; noise seeds are deterministic.** There is no "randomize every field without a persona" mode. |
| Curated sets | Required | Useful default | Required | **Generated personas are the curated default.** The device rail and popup select them. Advanced overrides are the escape hatch, not the default. |
| Location / timezone / locale | One geographic bundle | One visual group, with deliberate mismatch allowed | One group | **One Locale & location group in the editor; the popup has a city shortcut.** Selecting a city moves timezone and coordinates together. Languages remain a separate ordered list and are checked against the timezone. |
| Screen / WebGL | Locked bundle | Per-field, with seed visible | Preset-derived | **Screen, DPR, hardware, and GPU are constrained dropdowns in the editor; identity (UA, brands, platform key, touch) is read-only.** The groups are pinned together by default, not free text. A full hard-lock switch is marked *would need extension work*. |
| Hardware / platform | Immutable bundle | Editable with warnings | Derived from preset | **Platform/UA/client hints are hard read-only; cores/memory are constrained dropdowns.** The generator only offers values for the same operating system and the editor warns on implausible combinations. |
| IP / WebRTC | No IP control; disclose STUN | Show real egress, no fake IP | Network group; policy only | **No IP field. The popup and Network card say the IP is not spoofable. The proxy route is a real control. WebRTC policy is shown as a policy, not as anonymity.** |
| Proxy credentials | Do not store in extension | Provide route control | Network feature | **Keep the explicit proxy fields and authenticated HTTP/SOCKS relay flow, with masking and export exclusion.** This is a documented pre-1.0 risk, not an anonymity claim. |
| Explicit Apply | Required | Save/Apply | Minimal | **Keep Save for the editor and Apply to this tab in the popup. Do not add a second mandatory apply gate.** Current headers update through the worker; JavaScript patches need a reload. |
| Verification | First-class | First-class | Read-only test/drift | **Keep the `fps verify` hand-off.** An in-page “Verify” cannot start Chrome, so the disabled button and exact command are the honest design. A live fingerprint report would need extension work. |
| UI surface | Small | Two surfaces | Small | **Popup for status/frequent actions; full-tab advanced page for detail.** This is the existing architecture and the decided design. No side panel in 0.4.0. |

### The decided design

1. **One active persona slot.** The popup selects and toggles it; the worker
   applies one resolved persona. There is no multi-persona dashboard.
2. **Default to coherent generated personas.** The device rail is the curated
   set. `fps gen` is the source of truth for those personas.
3. **Advanced edits are explicit overrides.** The full-tab page can edit
   location, screen, hardware, GPU, and deterministic seeds, but it writes an
   override, marks the device `Customised`, and blocks Save on coherence errors.
4. **Identity is hard read-only.** User agent, client-hint brands, platform
   key, and touch points are derived from the selected device. They are not
   editable text fields.
5. **Location is grouped.** City selection moves timezone and coordinates
   together. Languages are an ordered list with a primary language and a
   timezone-coherence warning.
6. **Randomize means generated-persona selection and scoped group shuffles.**
   Pins are respected. Noise is seeded, not random per canvas read.
7. **IP is not a control.** The UI shows a non-spoofable egress statement and
   a proxy route. It never offers a fake IP or an "anonymous" badge.
8. **The full-tab page is the detailed surface.** The popup stays compact and
   links to `Advanced`.

## 3. Screen map

### Popup

```
Status / on-off
Device picker        Reroll   New
Pinned-field chips
Coherence verdict
Now reporting (UA, screen, cores/mem, locale, GPU, device)
IP: not spoofable — needs a proxy or VPN   [Set…]
Location & network (city, route, proxy fields, scoped shuffles)
Apply to this tab    Advanced →
```

The popup deliberately answers only: *who am I, where am I, what is my real
route, and how do I apply it?*

### Advanced full-tab page

The page is split into the existing cards:

1. **Identity** — read-only UA, brands, platform, touch.
2. **Locale & timezone** — timezone and ordered languages.
3. **Location** — city, latitude, longitude, derived city, snap.
4. **Screen** — preset, width, height, DPR, derived available area.
5. **Hardware** — logical cores, device memory.
6. **Graphics** — OS-matched WebGL renderer.
7. **Noise seeds** — deterministic canvas and audio seeds.
8. **Randomize** — all-groups or screen/CPU/GPU/noise shuffles.
9. **Pins** — the seven lockable groups.
10. **Coherence** — errors, warnings, reset actions.
11. **Profiles** — workspace/profile import/export, stats, diff, delete, clear.
12. **Applied** — what the selected persona will report.
13. **Network** — route, VPN inventory, proxy fields, honest readouts.

## 4. Control-by-control map

**Legend**

- **I — implemented** in the current extension.
- **W — would need extension work.** A decision exists, but the current UI does
  not implement it; this pass does not rewrite the UI.
- **N — deliberately not offered.** The capability is misleading, unsafe, or
  outside the extension boundary.

The capability audit reports **79 wired advanced controls**. The tables below
cover every distinct interactive control ID and every repeated control group.
Generated device buttons and language chips are one dynamic group each.

### Popup controls

| Control | Drives | Status |
| --- | --- | --- |
| `enabled` | `state.enabled`; `background.js` header/network sync | I |
| `personas` | `state.active`; `active` is stored and applied by the worker | I |
| `reroll` | `rerollCandidates()`; next whole persona, or seed rotation when only one fits | I |
| `reshuffle` (label **New**) | `rerollCandidates()` with locks; next generated persona | I — tooltip now says “keeping pinned fields”; `reshuffle()` passes `state.locks` to `rerollCandidates()` |
| `locks` (7 chips) | `state.locks` for `platform`, `browser`, `screen`, `hardware`, `locale`, `gpu`, `noise` | I |
| `network-link` | Opens the advanced page at `#network` | I |
| `quick-city` | `timezone` plus `geo` coordinates | I |
| `quick-route` | `proxy.mode` (`system` / `direct` / `fixed_servers`) | I |
| `quick-scheme` | `proxy.scheme` | I |
| `quick-host` | `proxy.host` | I |
| `quick-port` | `proxy.port` | I |
| `quick-save` | Commits city, route, and proxy through `commit()` | I |
| `data-shuffle="screen"` | `screenX`, `screenY`, `pixelRatio` from another generated persona | I |
| `data-shuffle="hardware"` | `hardwareConcurrency`, `deviceMemory` | I |
| `data-shuffle="gpu"` | `webglRenderer` | I |
| `data-shuffle="noise"` | `canvasSeed`, `audioSeed` through `rotateSeeds()` | I |
| `apply` | `applyNow` worker message; patches the active tab | I |
| `advanced` | `chrome.runtime.openOptionsPage()` | I |

### Advanced toolbar and navigation

| Control | Drives | Status |
| --- | --- | --- |
| `undo` | Draft history index | I |
| `redo` | Draft history index | I |
| `discard` | Resets draft to the saved baseline | I |
| `export` | Downloads the redacted current persona as JSON | I |
| `import-pick` | Opens the hidden profile file picker | I |
| `import-file` | Reads a profile JSON file into `import-text` | I |
| `save` | `diffPersona()` → `state.overrides[name]`; disabled on errors | I |
| `section-jump` | Opens the selected detail group and scrolls to its card | I |
| `devices` (dynamic) | `state.active`; generated persona selection | I |

### Locale and location

| Control | Drives | Status |
| --- | --- | --- |
| `timezone` | `persona.timezone` | I |
| `languages` (dynamic chips) | Ordered `persona.languagesZ`; click a non-primary tag to promote it, × to remove | I |
| `language-add` | Candidate language for the next add | I |
| `language-push` | Appends the selected language to `languagesZ` | I |
| `geo-place` | `persona.timezone` and `persona.geo` (city coordinates) together | I |
| `geo-lat` | `persona.geo.latitude` | I |
| `geo-lon` | `persona.geo.longitude` | I |
| `geo-snap` | Finds the nearest catalog city and sets timezone + coordinates | I |

### Display, hardware, graphics, and noise

| Control | Drives | Status |
| --- | --- | --- |
| `screen` | Preset sets `screenX` and `screenY` | I |
| `screenX` | `persona.screenX` | I |
| `screenY` | `persona.screenY` | I |
| `pixelRatio` | `persona.pixelRatio` | I |
| `hardwareConcurrency` | `persona.hardwareConcurrency` | I |
| `deviceMemory` | `persona.deviceMemory`; `null` is “not reported” | I |
| `webglRenderer` | `persona.webglRenderer`; choices are same-OS generated renderers | I |
| `canvasSeed` | `persona.canvasSeed` | I |
| `canvas-dice` | `rotateSeeds()` for both seeds | I |
| `audioSeed` | `persona.audioSeed` | I |
| `audio-dice` | `rotateSeeds()` for both seeds | I |
| Pin: Locale | `state.locks` key `locale` | I |
| Pin: Screen | `state.locks` key `screen` | I |
| Pin: Hardware | `state.locks` key `hardware` | I |
| Pin: Graphics | `state.locks` key `gpu` | I |
| Pin: Noise | `state.locks` key `noise` | I |

### Randomize and pins

| Control | Drives | Status |
| --- | --- | --- |
| `reroll-fields` | Shuffles screen, hardware, GPU, and noise from generated personas | I |
| `shuffle-screen` | Screen group only | I |
| `shuffle-hardware` | CPU/memory group only | I |
| `shuffle-graphics` | GPU group only | I |
| `shuffle-noise` | Deterministic seed rotation | I |
| `locks` (7 chips) | `state.locks`; same state as the popup and section pins | I |
| Lock: `platform` | Reroll keeps the OS | I |
| Lock: `browser` | Reroll keeps the browser | I |
| Lock: `screen` | Reroll keeps width, height, DPR | I |
| Lock: `hardware` | Reroll keeps cores/memory | I |
| Lock: `locale` | Reroll keeps languages/timezone | I |
| Lock: `gpu` | Reroll keeps WebGL vendor/renderer | I |
| Lock: `noise` | Reroll keeps canvas/audio seeds | I |

### Coherence

| Control | Drives | Status |
| --- | --- | --- |
| `reset-persona` | Deletes `state.overrides[name]` | I |
| `reset-all` | Clears all overrides and locks | I |

### Profiles and applied

| Control | Drives | Status |
| --- | --- | --- |
| `workspace-text` | Workspace JSON text input | I |
| `workspace-pick` | Opens the workspace file picker | I |
| `workspace-file` | Reads workspace JSON | I |
| `workspace-mode` | `merge` / `replace` | I |
| `workspace-export` | `buildWorkspace()` and download | I |
| `workspace-import` | `importWorkspace` worker message | I |
| `import-text` | Single profile or bundle JSON | I |
| `import-apply` | `importProfile` worker message; validates with `check()` | I |
| `stats-run` | Renders baked/workspace/imported/edited/pins/active/schema counts | I |
| `diff-run` | Field-by-field comparison of two resolved personas | I |
| `diff-a` | Left persona | I |
| `diff-b` | Right persona | I |
| `delete` | `deleteImported`; imported/workspace only; baked personas point to `fps delete` | I |
| `clear-local` | `clearLocalData`; keeps generated personas | I |
| `verify-run` | Disabled hand-off; shows `fps verify --extension --name NAME` | I (hand-off, not in-page execution) |

### Network

| Control | Drives | Status |
| --- | --- | --- |
| `proxy-mode` | `proxy.mode`: system, direct, fixed_servers | I |
| `proxy-url` | Provider URL text | I |
| `proxy-paste` | `parseProxyUrl()` → proxy fields | I |
| `proxy-scheme` | `proxy.scheme` | I |
| `proxy-host` | `proxy.host` | I |
| `proxy-port` | `proxy.port` | I |
| `proxy-username` | `proxy.username` | I |
| `proxy-password` | `proxy.password` | I |
| `proxy-apply` | `normaliseProxy()` → draft proxy | I |
| `proxy-forget` | Deletes username/password/authRequired from the draft | I |
| `proxy-clear` | Sets `proxy.mode = system` | I |

### Read-only displays (not controls)

These are views of the resolved persona or worker state; they do not accept
input.

| Display | Source | Status |
| --- | --- | --- |
| `ro-ua`, `ro-brands`, `ro-platform`, `ro-touch` | Resolved persona; UA/client hints/platform are derived | I |
| `ro-avail` | `derived()` from screen size and OS chrome | I |
| `geo-city`, `geo-status` | `geo` + `nearestCity()` + `check()` | I |
| `coherence-count`, `checks` | `check()` / `summarise()` | I |
| `randomize-status`, `status`, `banner` | Draft/status text | I |
| `dirty` | Draft vs saved baseline | I |
| `workspace-status`, `import-status`, `delete-status` | Operation results | I |
| `stats-out`, `diff-out` | Computed in the page | I |
| `verify-note` | Exact CLI hand-off | I |
| `ap-name`, `ap-seeds`, `ap-overrides`, `ap-egress` | Applied persona/override summary | I |
| `vpn-list` | `fps vpn --sync` local JSON; never starts a tunnel | I |
| `ro-ip` | Honest non-spoofable egress statement | I |
| `ro-proxy`, `ro-bypass` | Resolved proxy description | I |
| `ro-launch` | `fps launch` command for the route | I |
| `ro-webrtc` | WebRTC policy description | I — copy now says local/private host candidates are filtered, non-proxied UDP is blocked when proxied, and STUN may reveal a public IP |
| `ro-tls` | Extension leaves ClientHello alone; optional `fps launch --tls` is CLI-only | I |
| popup `verdict`, `summary`, `ip-note`, `quick-note` | Resolved persona/coherence/IP note | I |

## 5. Decisions that are intentionally not controls

| Not offered | Why | Status |
| --- | --- | --- |
| Editable / fake public IP | The extension cannot change the packet source address. An input would be a lie. | N |
| Live egress IP/ASN/country in the extension | Would require a third-party network request; the project keeps the extension offline. Use `fps egress NAME`. | N in extension; CLI exists |
| WebRTC “protected” badge or STUN self-test | The policy reduces host-candidate leakage when proxied; it does not hide a public address from STUN, and an in-page test would need network work. | N / W |
| TLS/JA3/JA4 toggle | TLS is below the extension boundary. `fps launch --tls` is the separate optional CLI bridge. | N for extension; CLI exists |
| Font controls | Fonts leak through CSS, metrics, canvas, and rendering; the extension does not spoof them. | N |
| HTTP/2 settings control | HTTP/2 fingerprinting is below the extension boundary. | N |
| Per-site allowlist | Not in 0.4.0; it is a new storage/application model and needs its own design. | N |
| Multiple concurrent persona slots | Needs isolated browser profiles and launcher changes, not a second dropdown. | N |
| Hard-lock all hardware/screen/GPU groups | Current UI uses constrained dropdowns + pins; a true immutable bundle is a separate design. | W |
| “Location profile” that also sets languages and IP | Current city control moves timezone + coordinates; languages are separate, and IP is not controllable. A one-dropdown bundle is not implemented. | W |
| Searchable full IANA timezone list | Current control uses `Intl.supportedValuesOf()` in the editor when available; the popup quick city uses the catalog. No separate search UI. | W |
| Proxy credential vault / session-only credentials | Current credentials are stored in extension storage with masking and export exclusion. A vault is a larger secret-management feature. | N for 0.4.0 |
| Mandatory second Apply gate | Save + Apply-to-tab is the current model; headers update through the worker, JavaScript patches need reload. | N |

## 6. Honest limits

These are product limits, not missing UI polish:

- **TLS/JA3/JA4:** the extension and a plain `fps launch` do not change the
  ClientHello. `fps launch --tls` is an optional local `ja3proxy` bridge and is
  not available in the extension.
- **WebRTC/STUN/IP:** the extension filters host candidates and sets
  `disable_non_proxied_udp` when a proxy is configured. It cannot hide a public
  IP address from STUN, and it cannot change the public IP. A proxy or OS VPN
  is the only egress control.
- **Fonts:** not spoofed. Font metrics, fallback, and canvas/CSS behavior remain
  host-derived.
- **HTTP/2 and TCP fingerprints:** not spoofed. They remain separate transport
  signals even with the optional TLS bridge.
- **Mobile personas:** coherent as data, not mobile behavior. A desktop
  browser still behaves like a desktop browser for input and media queries.
- **Pre-1.0:** fp-spoof 0.4.0 is not a production anti-detect browser and makes
  no “anonymous” or “undetectable” claim.

## 7. Copy corrections and open gaps

This pass corrected the two copy defects identified above; the layout and
control surface did not change.

### Resolved copy corrections

1. **Popup New tooltip.** Before: “Roll a whole new identity, ignoring pins.”
   After: “Roll a whole new identity, keeping pinned fields.” `reshuffle()`
   passes `state.locks` to `rerollCandidates()`, so the pins are honored.
2. **WebRTC copy.** Before: `ro-webrtc` and `ipSummary()` said “no local IP
   leak” and “WebRTC blocked”. After: the UI says local/private host candidates
   are filtered, non-proxied UDP is blocked when a proxy is configured, and
   STUN may still reveal a public IP. The patch never blocked public STUN
   candidates, so the old copy overstated the policy.

### Open gaps

3. Platform/UA/touch are read-only, but screen/CPU/GPU remain constrained
   editable dropdowns. A hard-lock bundle is a future design, not a 0.4.0
   capability.
4. The location city picker changes timezone and coordinates, not languages;
   language/timezone coherence is a warning, not an automatic match.
5. `fps verify` remains a CLI hand-off. The disabled in-page button is
   intentional; no extension can start Chrome.
