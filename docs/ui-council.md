# Facet UI Council Decision

**Status:** accepted for the persona-control GUI in the 0.4.x line. The popup
quick-tune decision in [`ui-council-2026-11-04.md`](ui-council-2026-11-04.md)
supersedes this document's popup control map where they differ.

**Product name:** Facet. The repository and Python distribution remain
`fp-spoof`; the 0.4.x command remains `fps`.

**Terminology:** **Janus** is the dual-surface guarantee: the JavaScript
surface and the request headers come from the same persona. **Hecate** is the
three-way guarantee: the JavaScript surface, the headers, and the network /
WebRTC policy come from that same persona. These are codenames for invariants,
not separate products.

**Scope:** the Chrome/Edge extension popup and full-tab editor, plus the hand-off
to the `fps` CLI. This document is binding for this pass: the code implements
the synthesis below.

The council had three independent reviewers with different priorities. They
were allowed to disagree; the disagreement is recorded before the synthesis.

## 1. Council

### Priya - Security & Privacy Reviewer

**First duty:** no control may lie about what it enforces.

**Recommendation:** keep one active persona slot. Use a small popup for status
and action, and a full-tab editor for deliberate edits. Every editable field
must have a real runtime consumer. Identity fields that are derived from the
selected browser and OS (user agent, client hints, platform key, touch points)
must remain read-only. The location city control must move timezone and
coordinates together. No IP input. Proxy configuration and the WebRTC leak
policy are the only network controls; both must state their scope and remaining
leak.

**Concrete requirements:**

- Remove any claim that an IP address can be spoofed by the extension. The egress
  row must say the public IP is unchanged without a proxy or OS VPN.
- WebRTC must be represented as a policy, not as anonymity. The UI must say
  local/private ICE candidates are filtered when the guard is on, non-proxied
  UDP is blocked only when a proxy is configured, and STUN can still reveal a
  public address.
- TLS, JA3/JA4, HTTP/2, fonts, and native GPU behavior must be visible limits,
  not controls.
- A proxy credential must never appear in an export or a workspace.
- A persona with an incoherent identity must not silently save. Warnings may be
  saved only when the UI explains that a detector may notice.

**Rejects:** editable user agent, fake IP field, "anonymous" or "undetectable"
badge, WebRTC "protected" claim, per-read canvas noise, editable TLS toggle,
multiple concurrent persona slots in this release.

### Maya - First-Run Usability & Accessibility Reviewer

**First duty:** a new user can understand the product without reading the
source, and every control is usable by keyboard, screen reader, and reduced
motion.

**Recommendation:** the popup is the first-run surface. It must explain the
missing `fps gen` step in place, name the active persona, show what the page will
report, and offer one primary action. The advanced editor must have a visible
active-slot control, labelled groups, focus-visible rings, no icon-only
controls, and status text announced with `aria-live`. Randomize must show which
dimensions will be re-rolled before the user presses the button, not after.

**Concrete requirements:**

- When no personas exist, show a real first-run card with the exact command
  `fps gen --all`, the extension reload step, and a link to Advanced. Do not
  leave only a disabled select.
- The enable switch needs an accessible name, not just a `title` tooltip.
- The editor rail must say which persona is active and provide a button to make
  the selected persona active. Selecting a row to edit must not silently change
  the active persona.
- The Randomize card must have checkboxes for Screen, CPU, GPU, and Noise, with
  a single "Shuffle selected" action. Pins still win; the chosen scope is
  visible before the action.
- Status and error text must use the existing `role="status"` or
  `aria-live="polite"` elements. Do not rely on color alone.
- The layout must remain usable at 900 px and with `prefers-reduced-motion`.

**Rejects:** a wall of 79 simultaneous controls, icon-only actions, a hidden
randomization mode that rerolls fields the user did not select, a first-run
screen that only says "run the CLI", and an advanced rail that changes the
active persona merely because a row was clicked.

### Tomas - Power-User, CLI Parity & Reproducibility Reviewer

**First duty:** the GUI and `fps` produce the same persona, and a visible seed
can reproduce a page.

**Recommendation:** keep the editable overrides model, but make the active slot
explicit. The editor should show the resolved persona, the override count, and
the exact `fps launch` / `fps verify` hand-off. The canvas and audio seed fields
must be editable and stable across repeated reads and reloads. The workspace
export must remain credential-free. GUI-only state must be clearly separated
from a persona: pins, the active slot, and the randomize scope are not the same
thing as a persona field.

**Concrete requirements:**

- The popup device picker and the editor "Use for spoofing" button must write the
  same `active` key the service worker resolves.
- Every editable field must round-trip through `state.overrides` and survive a
  popup close and a browser restart.
- A seed change must change the observed canvas/audio hash, and the same seed
  must produce the same hash on repeat and after reload.
- The randomize scope is session-only; it must not silently become part of the
  persona or an export.
- The GUI must name the `fps` hand-off instead of pretending a page can run the
  launcher or verify a network route.
- The three-way check must be named Hecate; the dual-surface check must be named
  Janus, consistently in docs, UI, and README.

**Rejects:** per-call randomness, an invisible active persona, a GUI-only export
format, "Apply" that implies it starts a new browser, and a GUI that claims a
proxy route is verified without invoking the launcher.

## 2. Conflicts and resolution

| Question | Priya | Maya | Tomas | Binding decision |
| --- | --- | --- | --- | --- |
| One active persona or many? | One | One default, many editable | One active slot | **One active slot.** Concurrent profiles need separate browser profiles; not this release. |
| Per-field editing? | No | Yes | Yes, with reproducibility | **Yes, in the full-tab editor.** Every edit is an override on one selected device, validated and marked Customised. |
| Identity fields | Immutable | Editable with warnings | Derived from device | **UA, client hints, platform key, and touch points are read-only.** Selecting a device changes them as a bundle. |
| Randomize | No user randomization | Visible choice | Deterministic seeds | **Visible scope checkboxes plus one action.** Pins win; seeds are stable; no per-read noise. |
| Location | One bundle | One visual group | One bundle | **City changes timezone and coordinates together.** Manual coordinates remain allowed but are checked and warned. |
| Network | No IP control | Show real egress | CLI parity | **Proxy route and WebRTC leak guard are controls; public IP and STUN are stated limits.** |
| Active selector | Popup only | Popup plus editor | Explicit in both | **Popup picker and editor "Use for spoofing" both write `active`.** Rail selection alone only edits. |
| First run | Status first | Guided first run | Do not hide the CLI | **Popup first-run card names `fps gen --all`; no fake in-page setup.** |
| Layout | Small | Two surfaces | Minimal permanent surface | **Status popup + full-tab Active-Slot Ledger.** No side panel. |

## 3. Binding synthesis: the Active-Slot Ledger

The decided layout is **the Active-Slot Ledger**: a compact status popup for
selection and immediate action, plus a full-tab editor with a device rail and a
vertical ledger of persona groups. The active slot is explicit in both
surfaces. The editor writes only to the selected persona; it does not quietly
switch the active slot.

```
POPUP
  status + enable
  active device picker   Reroll   New
  pins
  Janus verdict
  Now reporting
  IP / route limit       Set...
  Location & network     Save
  shuffle one dimension
  Apply to this tab      Advanced

FULL-TAB ACTIVE-SLOT LEDGER
  rail: devices + active marker + [Use for spoofing]
  Janus banner / first-run status
  Identity (read-only)
  Locale & timezone
  Location
  Screen
  Hardware
  Graphics
  Noise seeds
  Randomize scope + [Shuffle selected]
  Pins
  Coherence / Hecate note
  Profiles & applied
  Network: route, WebRTC leak guard, proxy, limits
```

### Scope vocabulary

- **Persona-level:** written to `state.overrides[name]` or the persona's
  selected device; travels with an export/workspace and survives restart.
- **Active slot:** one key, `state.active`; selects which persona the worker and
  popup apply. It is not a persona field.
- **App-level:** `enabled`, `locks`, imported/workspace persona maps, and the
  active slot. These survive restart but are not part of a persona export.
- **Session-level:** an unsaved draft, the randomize checkbox selection, an open
  details group, focus, and "Apply to this tab". These are intentionally not
  persisted, except the result of a saved edit.
- **Tab-level:** `Apply to this tab` injects the resolved persona into the
  current tab; headers and the worker state are broader.

## 4. Complete control map

### Popup

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `enabled` | Toggles `state.enabled`; the worker clears/applies headers and network on change. | App-level |
| `personas` | Writes `state.active`; the worker resolves that device on the next sync. | Active slot |
| `reroll` | Finds candidates honoring pins; switches to the next whole persona, or rotates noise when only one candidate fits. | Active slot / persona-level seeds |
| `reshuffle` (New) | Same candidate search as Reroll, but always selects the next whole persona. Pins are honored. | Active slot |
| lock chips (`platform`, `browser`, `screen`, `hardware`, `locale`, `gpu`, `noise`) | Toggles one pin in `state.locks`; pins affect Reroll/New and scoped shuffles. | App-level |
| `quick-city` | Writes `timezone` and `geo` from the selected catalog city. | Persona-level |
| `quick-route` | Selects `system`, `direct`, or `fixed_servers`; fixed mode reveals proxy fields. | Persona-level proxy |
| `quick-scheme`, `quick-host`, `quick-port` | Edit the proxy draft; no write until `quick-save`. | Persona-level proxy |
| `quick-save` | Validates and writes city, route, and proxy through the same `setState` path; applies headers immediately. | Persona-level |
| `data-shuffle="screen"` | Replaces screen width, height, and DPR from another generated persona; pinned screen is refused. | Persona-level |
| `data-shuffle="hardware"` | Replaces cores and memory from another generated persona; pinned CPU is refused. | Persona-level |
| `data-shuffle="gpu"` | Replaces the WebGL renderer from another generated persona; pinned GPU is refused. | Persona-level |
| `data-shuffle="noise"` | Rotates canvas and audio seeds deterministically; pinned noise is refused. | Persona-level |
| `apply` | Sends `applyNow`: reinjects the resolved persona into the active tab. It does not change headers or egress. | Tab-level |
| `network-link` | Opens the editor at the Network card. | Navigation |
| `advanced` | Opens the full-tab editor. | Navigation |
| first-run card | Appears only when `personas.json` has no devices; names `fps gen --all` and the extension reload step. | Informational |
| `ip-note` | Names the real route, or says the public IP is not spoofable without a proxy/VPN. | Read-only |

### Editor shell and active slot

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `devices` (row) | Selects a persona for editing only; does not change the active slot. The row shows `active` when it is the current slot. | Active-slot view |
| `activate` | Writes `state.active = name` and syncs; the rail then marks that row active. | Active slot |
| `section-jump` | Opens the containing details group and scrolls to the selected card. | Session-level |
| `undo` | Moves backward in the in-memory draft history. | Session-level draft |
| `redo` | Moves forward in the in-memory draft history. | Session-level draft |
| `discard` | Resets the draft to the saved baseline. | Session-level draft |
| `export` | Downloads the resolved draft as credential-free JSON. | Persona-level file |
| `import-pick`, `import-file` | Load profile JSON into the import text area; no write until Import. | Session-level |
| `save` | Diffs the draft against the baked persona and writes `state.overrides[name]`; disabled on coherence errors. | Persona-level |
| `dirty` | Reports whether the draft differs from the saved baseline. | Read-only |

### Locale and location

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `timezone` | Changes the timezone and moves coordinates to the catalog city for that zone when one exists; warns if the language does not match. | Persona-level |
| `languages` chips | The first tag is `navigator.language`; clicking another tag promotes it; `x` removes it. | Persona-level |
| `language-add`, `language-push` | Appends the chosen language to the ordered list. | Persona-level |
| `geo-place` | Sets timezone and coordinates together from the catalog. | Persona-level |
| `geo-lat`, `geo-lon` | Set manual coordinates; values outside the earth are errors and distant values are warnings. | Persona-level |
| `geo-snap` | Moves timezone and coordinates to the nearest catalog city; keeps the existing accuracy. | Persona-level |
| `geo-city`, `geo-status` | Show the resolved city and the distance warning. | Read-only |

### Display, hardware, graphics, noise

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `screen` | Preset sets width and height. | Persona-level |
| `screenX`, `screenY` | Set the reported screen size; `derived()` recomputes available area and orientation. | Persona-level |
| `pixelRatio` | Sets `devicePixelRatio`; desktop values above 2 are errors. | Persona-level |
| `hardwareConcurrency` | Sets logical cores; values are constrained and checked for the platform. | Persona-level |
| `deviceMemory` | Sets memory or `null` for "not reported"; iOS is capped at 8 GB. | Persona-level |
| `webglRenderer` | Chooses an OS-matched WebGL renderer; the vendor is derived with it. | Persona-level |
| `canvasSeed` | Editable deterministic canvas seed. | Persona-level |
| `audioSeed` | Editable deterministic audio seed. | Persona-level |
| `canvas-dice`, `audio-dice` | Rotate both seeds through `rotateSeeds()`. | Persona-level |
| section Pin buttons (`data-lock`) | Toggle the same seven app-level pins as the popup. | App-level |

### Randomize and pins

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `roll-screen`, `roll-hardware`, `roll-gpu`, `roll-noise` | Choose which dimensions the next selected shuffle may change. All start checked. | Session-level choice |
| `roll-selected` | Runs `applyShuffle()` for exactly the checked dimensions; refuses pinned groups. | Session-level action, persona-level result |
| `reroll-fields` | Shuffles all four groups at once, honoring pins. | Persona-level result |
| `shuffle-screen` | Shuffles screen only. | Persona-level result |
| `shuffle-hardware` | Shuffles cores/memory only. | Persona-level result |
| `shuffle-graphics` | Shuffles the renderer only. | Persona-level result |
| `shuffle-noise` | Rotates canvas/audio seeds only. | Persona-level result |
| `locks` chips | Toggles the seven app-level pins. | App-level |
| `randomize-status` | Reports what was shuffled, what was pinned, or that one persona is not enough. | Read-only |

### Coherence, profiles, applied

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `checks`, `coherence-count` | Render `check()` errors/warnings, including the WebRTC-off warning and location distance. | Read-only |
| `reset-persona` | Deletes `state.overrides[name]` and reloads the baseline. | Persona-level |
| `reset-all` | Clears all overrides and pins. | App-level |
| `import-text`, `import-apply` | Validate and import one profile or bundle through the worker. | App-level imports |
| `workspace-text`, `workspace-pick`, `workspace-file`, `workspace-mode` | Load and choose merge/replace for a workspace. | Session-level draft |
| `workspace-export` | Builds a credential-free versioned workspace. | App-level file |
| `workspace-import` | Validates and applies a workspace through the worker. | App-level |
| `stats-run` | Renders counts for baked, workspace, imported, edited, pins, active, schema. | Read-only |
| `diff-a`, `diff-b`, `diff-run` | Compare two resolved personas field by field. | Read-only |
| `delete` | Deletes an imported/workspace persona after a second click; baked devices point to `fps delete`. | App-level |
| `clear-local` | Clears overrides, pins, imports, and workspace state after confirmation; baked personas remain. | App-level |
| `verify-run`, `verify-note` | Disabled in-page hand-off naming `fps verify --extension --name NAME`. | Read-only |
| `ap-name`, `ap-seeds`, `ap-overrides`, `ap-egress` | Show the resolved active name, seeds, override count, and route. | Read-only |

### Network

| Control | Exact behavior | Scope |
| --- | --- | --- |
| `proxy-mode` | Selects `system`, `direct`, or `fixed_servers`. | Persona-level proxy |
| `proxy-url`, `proxy-paste` | Parse a provider URL into the proxy draft. | Persona-level proxy |
| `proxy-scheme`, `proxy-host`, `proxy-port` | Edit the proxy draft. | Persona-level proxy |
| `proxy-username`, `proxy-password` | Edit credentials; SOCKS credentials are dropped because Chrome cannot send them. | Persona-level proxy |
| `proxy-apply` | Validates the proxy and puts it in the draft; Save writes it. | Persona-level proxy |
| `proxy-forget` | Removes username/password/authRequired from the draft. | Persona-level proxy |
| `proxy-clear` | Sets `proxy.mode = "system"`; the OS route applies after Save. | Persona-level proxy |
| `webrtc-policy` | `filter` enables the page-side local/private ICE candidate guard and, with a proxy, `disable_non_proxied_udp`; `off` disables both in the extension, launcher, and TLS bridge. It never changes the public IP. | Persona-level network policy |
| `vpn-list` | Displays `fps vpn --sync` output; never starts or verifies a tunnel. | Read-only |
| `ro-ip`, `ro-proxy`, `ro-bypass`, `ro-launch` | Display the real route, the launcher hand-off, or the non-spoofable limit. | Read-only |
| `ro-webrtc` | States the exact guard and the remaining STUN limitation. | Read-only |
| `ro-tls` | States that the extension leaves the ClientHello unchanged. | Read-only |

## 5. Rejected options

| Rejected | Why |
| --- | --- |
| Fake public IP field or IP "spoof" toggle | The extension cannot change the packet source address. |
| Live egress lookup inside the extension | Requires a third-party network request and breaks the offline claim; use `fps egress`. |
| "WebRTC protected" badge or STUN self-test | The guard filters local/private candidates; STUN can still reveal a public address. |
| TLS/JA3/JA4 toggle in the extension | Below the extension boundary. `fps launch --tls` is the separate optional bridge. |
| Font, HTTP/2, or TCP controls | Not enforced by this extension; exposing them would be false precision. |
| Editable user agent / platform / touch points | They must change as a coherent device bundle, not as independent knobs. |
| Per-call random canvas/audio noise | Unstable output is itself a fingerprint signal; seeds are deterministic. |
| Invisible "randomize all" action | The user must see which dimensions are in scope before pressing the action. |
| Rail click immediately changing the active slot | A user editing a device should not silently change what every tab reports; an explicit button is safer. |
| Multiple concurrent profiles in this release | Requires isolated browser profiles and a different launcher/storage model. |
| Per-site allowlist | A separate application and storage model; not in 0.4.x. |
| Mandatory second Apply gate | Save writes overrides and syncs headers; Apply to this tab is an explicit tab refresh aid. |

## 6. Honest limitations

- **Public IP:** no control changes it. A proxy or OS-level VPN is the only
  egress control. The extension can configure a proxy; it cannot verify the
  route.
- **WebRTC/STUN:** the page guard filters local/private ICE candidates when on.
  With a proxy, Chrome also blocks non-proxied UDP. A public STUN candidate can
  still reveal the public address.
- **TLS/JA3/JA4:** the extension and a plain `fps launch` leave the ClientHello
  alone. `fps launch --tls` is optional, external, and not an extension feature.
- **Fonts, HTTP/2, TCP, native GPU behavior:** not spoofed.
- **Date and workers:** `Date` formatting and local date getters follow the
  persona, and dedicated/shared worker scopes receive the same patch before
  their script runs. Page service workers are not patched; classic workers with
  relative `importScripts()` are outside the supported worker shape.
- **Mobile personas:** coherent data, not mobile behavior. A desktop browser
  still behaves like a desktop browser.
- **Proxy credentials:** stored in extension storage, masked in readouts, and
  excluded from exports; they are not in a separate vault.
- **Verification:** `fps verify` is the observed check. The editor's disabled
  Verify button cannot start Chrome from a page.
- **Pre-1.0:** Facet is not an anti-detect browser and makes no anonymity or
  undetectability claim.

## 7. Verification contract

The implementation is accepted only when:

1. the popup's persona picker and the editor's `Use for spoofing` button both
   change the active slot observed by a real page;
2. edits to screen/DPR, cores/memory, timezone/locale/geolocation, WebGL, and
   canvas/audio seeds change the observed page values and match the resolved
   persona;
3. the same seeds produce the same canvas/audio hashes on repeat and after
   reload;
4. the randomize scope changes only the checked groups when `Shuffle selected`
   is used;
5. the saved state survives closing the popup, leaving the editor, and restarting
   the browser with the same profile;
6. the WebRTC guard's `filter`/`off` choice is stored and the service worker
   reports the corresponding policy with a proxy;
7. a static test fails if the council file, required control IDs, or the
   network-policy wiring disappears;
8. `pytest` is green and the real-Chrome GUI test passes when Chrome is
   available.

The observed-behavior test is `tools/gui_controls_roundtrip.py`, promoted by
`tests/test_gui_controls.py`. It launches Chrome with the extension and without
the launcher's CDP identity override, drives the real popup/editor controls,
reads the page through the same probe used by `fps verify`, restarts the browser
with the same profile, and compares the observed values to the persona the
extension actually resolves.
