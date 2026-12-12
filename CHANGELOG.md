# Changelog

## 0.4.1 — move the exit, not the identity

- `fps browse evade` retries a page on another exit when the site refused the
  address. The browser, profile and cookies stay; only the route changes, because
  a `403`/`429` is about where the request came from, and a new persona would make
  the site read a different visitor. The refused route is cooled for that host for
  30 minutes (`blocks.json`, hashed URLs, mode 0600) so the immediate retry and a
  later claim both avoid it; the route that worked is tried first because the move
  updates the persona's route. A challenge needs `--force` (or `solve` first) since
  it can be the browser, not only the address. `fps browse go URL --evade` does the
  move inside one navigation, and `fps agent --render --evade` does it for the
  one-shot agent with at most two routes. Measured against two local exits where
  the origin 403'd one and allowed the other: `snapshot` reported `denied`, `evade`
  cooled the refused route and returned the page on the next one, and the agent
  reported `attempts: 2` with both routes.

- `fps browse stream` reloads the page, watches `Network.responseReceived` and the
  resource timeline for `m3u8`/`mpd`/`mp4`/`m4s`/`webm`, and lists them with the
  mime and where they were found. `--play` starts the first playlist in mpv,
  ffplay or vlc through the session's own route and UA with the page as referer,
  detached and logged under the session, because a live stream outlives a command
  and closing the browser should not end it. Verified with a local HLS page through
  a local exit: the master playlist was found and ffplay was started with the route
  and referer.

- `fps pool clear-blocks` clears the per-host cooldowns. Cooling lives in
  `~/.fp-spoof/blocks.json` and expires on read, so a route that a site refused
  twenty minutes ago is not handed back at once.

## 0.4.0 — Phase 0 release hardening

- `fps browse open` says when the session's profile was left by a browser that did
  not write it. A killed browser leaves whatever it had not committed behind, and
  `open` used to start on that profile silently, so an agent read a site logged out
  again as the site's own doing. Every close now records how its browser ended, and
  `open` reports it as `previous` when that ending cost writes: `ended_with:
  sigterm`/`sigkill` for a browser that had to be signalled, and `ended_with: no
  close` when the session record was still on disk, which only happens when nothing
  closed that browser. Both carry `writes_at_risk` and a note. Measured by
  SIGKILLing a session's browser and reopening it: the open named the missing close,
  and the profile held no cookie and no localStorage entry.

- `fps browse close --timeout SECONDS` sets how long a close waits for the browser
  to exit before it signals it, for a browser slow to write a large profile. A zero
  or negative timeout is refused before anything is touched.

- A browsing session keeps the persona between commands. Emulation belongs to
  the CDP session that sent it, so `fps browse` used to revert to the stock
  browser the moment a command returned: a page computing on a timer, a worker
  started late, or a promise resolving afterwards was measured as stock Chrome
  even though every command reported success. `browse open` now starts a small
  keeper process that holds one session for the life of the browser, re-applies
  the persona whenever the page stops reporting it, and keeps the worker
  installer running, so a service worker that starts while nothing else is
  attached is configured too. Commands attach and act without applying, because
  Chrome rejects a second locale override outright ("Another locale override is
  already in effect"). `fps browse close` stops the keeper.

- The keeper holds the whole reading, not just the user agent. A session that
  lost its metrics override kept its user-agent override, so a keeper comparing
  user agents reported a page measuring the host window as healthy:
  `Emulation.clearDeviceMetricsOverride` left `inner: [1600, 900]` and
  `avail height 900` where the persona's viewport read `813` and `875`. The
  keeper now records the reading the page gave after its last apply (user agent,
  timezone, screen, viewport, pixel ratio) and re-applies on any drift from it,
  so window and screen metrics survive a closed command the way the user agent
  does.

- `fps browse open` waits for the keeper's first clean reading before it
  returns, so a session is never handed over on the stock browser. When the
  keeper cannot apply, `open` exits 1 with the keeper's error, keeps the session
  and names `fps browse restart` as the recovery instead of discarding it.

- `fps browse supervise` restarts keepers that die or stay wedged, for as long
  as it runs and for every running session or the `--session` names given. It
  replaces only the keeper: the profile, tabs and page state are left alone. A
  wedged keeper gets `--grace` seconds to recover first, and a restart that does
  not come back clean backs off instead of retrying in a tight loop.

- `fps browse supervise` also reopens a session whose browser died, on that
  session's own profile and its last URL. The tabs are not restored, and the
  profile is the same one rather than a copy, so whatever Chrome had already
  written to it is still there while writes it never committed are lost with it.
  A session whose proxy needed credentials is refused, not reopened blind,
  because those credentials are never written to the record.

- A session keeps its last five endings instead of one note, so `fps browse open`
  reports `previous.recent` -- how many of the kept endings cost writes and what
  they were -- and a browser killed again and again reads as a pattern instead of a
  single incident. Measured by killing the same session's browser three times with
  a reopen between: the third warning carried `recent: {"endings": 3,
  "cost_writes": 3, "ended": ["no close", "no close", "no close"]}`.

- `fps browse endings --session NAME` prints a session's kept endings, newest
  last, with the same `recent` summary a warning carries, so the profile's record
  can be read without reopening it. It reports a dead browser's unread record as
  `unreported` and leaves it on disk, so asking does not consume the warning the
  next `open` would give.

- `fps browse state` carries each running session's `recent` endings and names the
  sessions whose kept endings cost writes twice or more under `costing_writes`, so
  a profile that keeps losing cookies is visible before it is reopened. The exit
  status still reflects only a failing keeper, and a dead browser's record is
  written to the ending history before the listing prunes it, so listing cannot
  erase the warning the next `open` would give.

- `fps browse supervise` carries that warning when it reopens a dead browser: the
  reopen event and the run's summary both include `previous`, so an unattended run
  does not hide that the profile it reopened on may be missing writes. Measured by
  SIGKILLing a supervised session's browser and reading the event it emitted.

- `fps browse close` asks Chrome to close instead of signalling it, and waits for
  it to exit, because a clean close is when the browser writes recent cookies and
  storage to the profile: a `max-age` cookie set immediately before `close` was
  there on reopening, and the same cookie after SIGTERM was not. Signals are now
  the fallback for a browser that will not close, `open` ends a browser it could
  not configure the same way, and `close` reports which path ended it in `how`. A
  browser that survives both keeps its session record and `close` exits 1, rather
  than leaving a running browser with no record left to find it.

- `fps browse watch` blocks until the session's keeper holds a clean reading, so
  a script starts work on a page that is the persona rather than one that
  happened to load in the gap before the keeper applied. It exits 1 with the
  keeper's own error when the reading never becomes clean, and points at
  `fps browse restart` when there is no keeper to wait for.

- `fps browse state` exits 1 and names the sessions whose keeper is running but
  failing, so a loop can react instead of reading the JSON. A keeper that is
  alive and unable to apply -- the usual cause is another session holding the
  locale override -- means the pages in that session are the stock browser.

- `fps browse restart` replaces a session's keeper without closing the browser:
  the same profile, the same tabs and the page state in memory survive, and the
  command reports the replacement's first reading. Recovering a dead or wedged
  session used to mean `close` and `open`, which loses all of that.

- `fps browse state` reports each session's keeper: whether it is running, when
  it last applied, the reading it holds, and the last error when an apply keeps
  being rejected. Every failure used to be swallowed, so a session whose pages
  had quietly gone back to the stock browser looked exactly like a working one.

- A worker's WebGL now answers from the persona. The serialised worker body
  patched navigator, time and canvas, but not the two unmasked adapter queries,
  so creepjs read the physical adapter (`ANGLE Metal Renderer: Apple M4`) in its
  worker block while the page frame held the persona's M2. Both
  `WebGLRenderingContext` and `WebGL2RenderingContext` now return the persona's
  vendor and renderer for parameters 37445 and 37446, the same pair the page
  patch overrides.

- A service worker or shared worker now gets the persona before it runs.
  `patch.js` wraps the page's `Worker` and `SharedWorker` constructors, which
  covers a worker the page creates, but the browser starts a service worker
  from the registration in a target of its own, where neither the new-document
  script nor `Emulation.setUserAgentOverride` reaches it:
  `abrahamjuliot.github.io/creepjs` read `Chrome/156.0.0.0`,
  `userAgentData: Google Chrome 156` and the physical GPU there while the page
  frame held the Safari persona. `Target.setAutoAttach` with
  `waitForDebuggerOnStart` now pauses each worker at its first line, the
  launcher evaluates the same bootstrap the constructor shim builds, and the
  worker is resumed in a `finally` so a failed injection can never leave it
  paused. The same reading now returns the Safari user agent across contexts
  and no `userAgentData`.

- WebRTC no longer hands page script this machine's address. The guard used to
  filter private addresses and `.local` names and pass the public `srflx`
  candidate through, so `creepjs` read the host's real IPv4 and IPv6 from a
  Safari persona. Every candidate that carries an address is now filtered, and
  relay candidates are kept because their address is the relay's. The
  `--force-webrtc-ip-handling-policy=disable_non_proxied_udp` switch is kept for
  managed profiles, but measured on this build it changes nothing without an
  enterprise policy source: an ICE gather with it and without it returned the
  same candidates, so the page-side filter is what removes them. A STUN request
  still leaves the machine, which only the route can change.

- A Safari persona now sends none of Chromium's client hints, not just the
  identity trio. `https://browserleaks.com/client-hints` read a Safari persona
  with every `Sec-CH-UA*` header absent and `navigator.userAgentData` absent,
  and still received `Sec-CH-Prefers-Color-Scheme`, `Sec-CH-DPR`,
  `Sec-CH-Viewport-Width`, `Sec-CH-Viewport-Height`, `Sec-CH-Device-Memory` and
  `RTT`, `Downlink`, `ECT`. Chrome sends the `prefers-*` hints by default and
  the rest once a page opts in with `Accept-CH`, which is how a fingerprint
  test asks for them, so a local probe that never opted in could not see them.
  Chrome offers no way to suppress this set -- `--disable-features` with every
  `ClientHints*` name and `--disable-blink-features` both left the headers on
  the wire, and `Emulation.setClientHintsOverride` is not in this build -- so
  the extension's declarative rules, which can remove any named header, now
  cover the whole set. The verification page opts in with `Accept-CH` and
  asserts their absence, which makes the remaining gap measurable: a
  launcher-only run, and `fps browse`, report the headers that survive. The
  reading is saved in `docs/evidence/safari-client-hints.md`.

- The launcher's own CDP path stops sending Chromium's client hints for a
  Safari persona. Chrome derives every `sec-ch-ua*` header from the
  `userAgentMetadata` handed to `Emulation.setUserAgentOverride`; a Safari
  persona supplied an empty brand list, so Chrome sent `sec-ch-ua: ""` beside a
  real `sec-ch-ua-platform: "macOS"` and `sec-ch-ua-mobile: ?0` -- Chromium
  announcing itself under a Safari user agent on the first request. The
  protocol rejects `null` for that parameter and an empty object is not enough,
  so `user_agent_metadata()` returns nothing for a persona whose engine sends
  no hints and the parameter is left out entirely; the override then sends no
  hints and exposes no `navigator.userAgentData`. `fps verify` also compares
  the header by name instead of by value, because an empty `sec-ch-ua` counted
  as absent, and it names every `sec-ch-ua*` header that still arrives.

- A Safari or Firefox persona now sends no client hints, in the header and in
  JavaScript. The extension used to build `sec-ch-ua` from a Safari persona's
  empty brand list and get `Chromium/131`; it set that on every request and
  defined a `navigator.userAgentData` object with an empty brand list, while
  neither engine exposes either. The hint was the one field a server could read
  that contradicted the user agent on the first request, before any script ran.
  `src/hints.js` now decides per engine: a Chromium persona sets its brands,
  platform, mobile flag and platform version, and a Safari or Firefox persona
  has every `sec-ch-ua*` request header removed with `declarativeNetRequest`,
  while `patch.js` deletes `navigator.userAgentData` from the main and worker
  prototypes. `fps verify` asserts the absence for those personas -- `sec-ch-ua
  header absent` and `navigator.userAgentData absent` -- instead of scoring
  brands Safari never had, and the cross-context probe compares absence as a
  value, so a hint left behind is a failed row rather than a skipped one.

- A browsing session applies the whole persona again, and says so when it does
  not. Live testing found that `fps browse` had been sending
  `Page.addScriptToEvaluateOnNewDocument` before `Page.enable` on a fresh
  DevTools socket: Chrome answered with an identifier, installed nothing, and
  every command reported success while the page saw the stock browser's screen,
  `availHeight`, plugin array and window frame. The Page domain is now enabled
  first, a unit test asserts the order, and a live test asserts that
  `typeof window.__FPS_PERSONA__` is `object` and `screen.availHeight` is the
  persona's. The session window is also started at the persona's screen size,
  because a 1200px window holding a 1600px viewport is exactly the contradiction
  the screen-frame rule exists to catch. Three verbs an agent needs on a real
  site were added: `find` matches interactive elements by label, value, href or
  role, `select` chooses a `<select>` option by value or visible label (a native
  dropdown opens an OS menu CDP cannot click), and `back` walks the tab's own
  history. The skill gained the path table, the prelude check and the live
  detector recipe, so an agent can tell a refused site from an identity that
  stopped applying.

- Verification scores the fingerprint against itself, and the persona data now
  passes its own rules. `fps verify` adds five cross-field rules — the user
  agent's OS against `navigator.platform`, touch points per device, the desktop
  plugin family, the screen frame, and the `deviceMemory` rung — and a
  contradiction fails the run by name rather than hiding inside a per-field
  comparison. Mobile is scored on the screen/avail relation only: a phone's
  layout viewport is not inside its window, so `innerWidth > outerWidth` is what
  real phones report. The rules caught our own personas: the catalog offered 16,
  32 and 64 GiB readings that Chromium cannot emit at the versions it claims, so
  the rung table now lives in `fpr/device_memory.py` (0.25–8 before Chrome 147,
  2–32 desktop and 1–8 Android after) and is read by the generator, the editor's
  memory select, the popup's hardware bundles, the reconciler and the verifier.
  The shipped mirror's six impossible readings are rewritten to legal rungs.

- The cross-context probe reads the plugin family and `pdfViewerEnabled` in
  every document context, alongside the request headers and the `navigator`
  facts it already compared. FP-Inconsistent (ACM IMC 2025) found plugin count,
  PDF viewer support, logical core count, the screen frame and touch support
  among the attributes that separate a coherent fingerprint from a patched one;
  core count, touch points and `screen.avail*` were already compared in every
  context, so the plugin array was the gap. A worker has no plugin array, and
  the comparison says so instead of reporting a mismatch.

- The persona patch no longer leaves a detectable descriptor shape. Patched
  natives are tracked in a `WeakMap` instead of carrying a `__fpsOriginal__` own
  property, which tripped CreepJS's `failed own property names`,
  `failed descriptor keys` and `failed own keys names` checks at once. Wrapped
  methods are reinstalled on the prototype that actually owns them, with the
  original's descriptor flags and a native-shaped function (non-constructible,
  correctly named and arity, no marker property), so wrapping
  `addEventListener` no longer invents an own property on
  `RTCPeerConnection.prototype`. A worker-side getter that no prototype owns is
  published on the worker's navigator prototype instead of the navigator
  instance, where an own descriptor is itself the tell.
  `tools/stealth_probe.py` compares all of it against the same browser without
  the persona, so a regression shows up as a shape difference rather than a
  guess.

- An agent works here through a skill and one stateless command, not a server.
  `fps brief` prints the mission, the done gates, the last saved audit score with
  its failing rows, and the commands that observe; `fps brief --json` returns the
  same for a script. `skill/facet/SKILL.md` tells an agent to take a failing row
  as the specification, change one thing, and re-run the scored audit, with the
  rules that keep it honest. Nothing runs between calls and there is no protocol
  to keep compatible. The advanced page gains a **Work with an AI** card and a
  **Surface audit** card showing the last saved score, and
  `python tools/sync_audit.py` publishes that result to the one file a page can
  read.

- An agent can drive a browser, not just fetch pages. `fps browse open` starts a
  real Chrome with the persona applied before the first navigation and keeps it
  running; `snapshot`, `click`, `type`, `key`, `scroll`, `read`, `eval`, `shot`,
  `wait` and `close` each attach to it, do one thing and exit. The only process
  that stays alive is Chrome itself -- no daemon, nothing bound beyond loopback,
  no account -- and the attach never calls `Runtime.enable`, one command fewer
  for a page to see. A challenge comes back named with the vendor that served it
  and the honest next move; `wait --until free` waits
  for a person to clear it in the visible window, because no vendor documents
  what a solver would have to satisfy.

- The fingerprint-surface audit is scored and diffable, and covers the traps
  that descriptor shape does not. `tools/stealth_probe.py` measures descriptor
  facts, canvas behaviour, audio behaviour and realm agreement twice in the same
  browser -- persona on and off -- and scores each group, so "does the spoof
  leak" has a number and a named row. Each run is saved under
  `artifacts/stealth/`; `--diff` names the rows that broke or were fixed since
  the previous one, and `tools/ci.py` runs the probe before the release build
  (saying so out loud on a machine with no browser). Canvas noise now skips a
  uniform image: detectors require a cleared canvas to come back transparent and
  a solid 2x2 draw to keep the engine's own pixels, so perturbing those was
  itself the tell (`canvas masking detected`). The rule is palette-based, not
  single-colour: any draw with four or fewer colours is left alone, because a
  detector whitelist compares a two- or three-colour 2x2 render, and that render
  carries no entropy worth faking. A content draw is still noised,
  and the audit fails when it is not -- which is how a uniform-image helper that
  sat outside the page wrapper's scope, and silently disabled the noise through
  its `catch`, was caught.

- The audio seed now reaches rendered audio. It only ever perturbed
  `AnalyserNode` data, so an `OfflineAudioContext` graph summed through
  `AudioBuffer.getChannelData` was still the host's -- the one audio value a
  fingerprint reads. The channel data is now seeded per buffer and channel, once
  per buffer so a repeated `getChannelData` returns identical samples instead of
  drifting, and an all-zero buffer keeps its exact zeros. The audit fails when a
  rendered graph matches the stock browser, so this cannot silently regress.

- A same-origin iframe and a worker now report the page's persona. The audit
  compares `userAgent`, `platform`, `languages`, `hardwareConcurrency`,
  `deviceMemory`, `webdriver` and the client hints in both realms against the
  page, because CreepJS's worker module and fp-scanner's iframe flags read
  exactly those.

- `fps agent --persona NAME` sends a stored persona's user agent, client hints,
  language list and proxy route, so an automated client and the browser it
  stands in for tell one story. `--render` loads the page in a real browser with
  that persona applied, for sites that serve nothing without JavaScript;
  `--proxy` overrides the route, `--wait` allows late content, and the JSON
  report names the identity and route each request used.
- `fps agent` speaks SOCKS5 itself, including an upstream username and password,
  so a persona's authenticated proxy needs no sidecar relay. `gzip` and
  `deflate` responses are decoded instead of arriving as unreadable bytes.
- The persona store arms SQLite's busy wait *before* it switches the journal
  mode. Two `fps` processes writing one pool used to fail with "database is
  locked" from the WAL switch itself, before the timeout meant to absorb it.

- `fps workspace import` now refreshes `extension/personas.json` and the
  document-start persona, with the workspace's active persona as the mirror's
  default, so an imported workspace reaches the popup without a separate
  `fps extension --sync`. `fps gen --name` is refused when the command would
  create more than one profile, and `fps verify --extension` reports the
  persona's own browser and platform instead of the parser defaults.

- The popup's **Tune device** rows are generated from `TUNE_BUNDLES` in
  `extension/src/schema.js`, so each bundle's fields, option values, and labels
  have one declaration that the council decision names.

- Added `fps --version`. The version resolves through `fpr.version`, so the
  CLI, the build scripts, and the extension manifest read one value.
- The persona store now sets SQLite's `busy_timeout` and retries a write that
  meets a lock, so two `fps` processes can share one pool without losing rows.
- Narrowed three exception handlers in the validator and the workspace import
  that could turn a programming error into a zero score.

- Added `fps agent`, a fetch client for scripts and agents: declared user
  agent, `robots.txt` and `Crawl-delay`, per-host spacing,
  `Retry-After`/backoff on `429` and transient `5xx`, `ETag` revalidation, and
  challenge/block detection that reports and stops. Documented in
  [`docs/agent-browsing.md`](docs/agent-browsing.md).

- Added the dated 2026-11-04 popup council decision and the guided **Tune
device** panel: same-platform screen/DPR, CPU/memory, and GPU bundles; stable
noise rotation; a fatal-coherence block; and a copied `fps verify` hand-off.
Documented the public/private store-operations boundary without adding secrets.
- Made `fps gen --all` generate two whole-persona screen variants for every
desktop browser/platform pair, so the popup screen tuner has committed,
coherent choices without a temporary workspace preset. Refreshed the shipped
persona mirror and its release fixtures.

- Pinned `Date.prototype.toString`, `toDateString`, `toTimeString`, all local
  date getters, and `Intl.DateTimeFormat` to the persona timezone; added a
  worker bootstrap for dedicated and shared workers, including navigator,
  `Date`/`Intl`, and offscreen-canvas noise. Added a real-Chrome cross-context
  probe covering top/same-origin/cross-origin/about:blank/srcdoc frames, both
  worker kinds, request headers, and canvas/audio stability.

- Removed proxy credentials from the extension mirror, persona exports, and
  credential-free workspace exports. Credentials remain in the local store or
  extension storage and can be removed with **Forget credentials**.
- Added versioned workspace export/import with merge and replace modes.
- Added unsaved-change protection, undo/redo, discard, and a real before-unload
  guard in the advanced editor.
- Added **Clear local data**, which removes overrides, pins, imports, and
  workspace state without touching generated personas.
- Added deterministic release packaging, checksum, changelog/version checks,
  artifact secret scanning, and a single CI entrypoint.
- Kept proxy, privacy, and WebRequest access required: the launcher reads the
  applied route and authentication state from the service worker, and optional
  grants would leave those APIs unavailable to its clean-profile flow.
- Hardened workspace state and imported personas against malformed or partial
  values; invalid personas are rejected or skipped instead of crashing.
- Redacted proxy credentials from every page injection, JSON export, list
  output, and mirror extra, including credential-bearing URLs in free text and
  string proxy values.
- Fixed Intl/Date timezone spoofing, per-field pins during reroll and
  reshuffle, generated egress coordinates, Edge-on-Linux validation, malformed
  proxy URLs and ports, and haversine rounding at antipodal coordinates.
- Fixed the SOCKS route being cleared by a background storage write.
- Turned bad browser/platform pairs, non-positive counts, non-finite locations,
  relay ports, and unwritable export paths into documented exit codes instead
  of tracebacks.
- Hardened launcher failure handling: dead or closed CDP pipes, a browser that
  cannot start, and navigation errors now raise `LaunchError` and clean up.
- Persisted the launcher's proxy override in extension storage so a later
  service-worker sync cannot replace it with the baked persona's route.
- Normalized corrupt extension storage and coalesced startup/install syncs so a
  migration cannot clear a freshly applied route.
- Release validation now checks the README version marker and exact zip/source
  byte parity.
- Added release, workspace, redaction, scanner, and editor regression tests.
- Made `fps verify --json` emit valid JSON with no progress text, and covered both the launcher and extension paths with regressions.
- Packaged the browser catalog, location table, and complete extension into the
  wheel and sdist; installed commands resolve them from `<prefix>/share/fp-spoof`
  and seed a writable extension copy under `FPSPOOF_HOME`. Added archive asset
  audits and fresh-venv install coverage.
- Added the three-reviewer UI council decision, conflict record, and verified
  control-by-control GUI map in `docs/ui-council.md`, including IP, WebRTC,
  TLS/JA3, font, and HTTP/2 limits.
- Wired the WebRTC leak guard through the launcher and the optional TLS bridge,
  so Off also removes Chrome's non-proxied-UDP flag.
- Corrected user-facing WebRTC and proxy copy: local/private host candidates
  are filtered, STUN can still reveal a public IP, proxy edits are drafts until
  Save, and the New tooltip now says pins are kept.
- Adopted **Facet** as the product name and documented the competitive council
  and name decision; the `fp-spoof` repository/distribution and `fps` CLI stay
  compatible for 0.4.0.
- Security audit: owner-only database/workspace permissions, text-only popup
  rendering for imported personas, case-insensitive and username-only
  credential redaction, authenticated SOCKS5 TLS-bridge relay, and removal of
  the machine-specific VPN inventory from source and release packages.

## 0.3.0

- Added the grouped advanced editor, section picker, and toolbar icon set.
- Added SOCKS5 relay and optional TLS bridge support.
