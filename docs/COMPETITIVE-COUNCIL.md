# Facet Competitive Council and Naming Decision

**Status:** accepted for positioning after 0.4.0

**Scope:** competitive feature comparison, honest gap analysis, positioning, and
the product name. This is product research, not legal advice or trademark
clearance.

**Research date:** 2026-11-03. Prices and published limits change; verify them
before quoting. Vendor "undetectable" or "passed" claims are treated as vendor
claims unless an independent test is cited.

## 1. Council

The same three review roles from the UI council reconvened. They were given the
competitor research and asked to disagree.

### Priya — Security & Privacy

**Position:** keep the product local-first and narrow. Do not chase commercial
anti-detect parity by adding cloud profiles, team seats, or a fake-IP control.
The strongest trust claim is that personas, cookies, proxy credentials, and
exports never leave the user's machine unless the user explicitly exports them.
Use the name **Facet** because it describes coherence, not concealment.

Priya's strongest points:

- a local SQLite store and an extension with no telemetry are more defensible
  than a larger feature list backed by a vendor cloud;
- TLS/JA3, HTTP/2, fonts, and public IP are the honest boundary; claiming them
  casually would turn a useful research tool into a false promise;
- the product should never use "anonymous," "undetectable," or "bypass" as a
  headline;
- WebRTC can still expose a public address through STUN even when local/private
  host candidates are filtered.

### Maya — Product & UX

**Position:** commercial users will compare the product on profiles, proxy
control, automation, and live checks. A local-only tool can win, but only if it
makes its one-persona workflow obviously better and easier to verify. She likes
**Veilmark** because it is more distinctive than the generic word "Facet."

Maya's strongest points:

- every serious competitor offers isolated profiles; one active slot is a
  deliberate limitation, not a feature users will understand without help;
- a visible verification report is more valuable than another fingerprint
  dropdown;
- the name should be memorable, easy to say, and not sound like an attack tool;
- if the product is local-only, say that on the first screen rather than
  burying it in packaging details.

### Tomas — Maintainer & Packaging

**Position:** do not build a browser fork, cloud service, mobile emulator, or
team permission system in this release line. Every persisted field and
supported surface is a migration and test burden. He prefers **Tessera** for its
engineering tone, but accepts **Facet** if it always carries a two-word lockup
because "Facet" is a common word.

Tomas's strongest points:

- the extension plus CDP launcher can reach the automation-wrapper ceiling, not
  the engine-fork ceiling;
- concurrent profiles and per-profile cookies need a new storage and launcher
  model; that is not a 0.4.0 checkbox;
- `fp-spoof` and `fps` are already installed contracts; a display-name change
  must not break commands, package paths, or workspace JSON;
- a name is not a feature; the product still has to be honest about what it
  cannot spoof.

## 2. Competitive evidence

### 2.1 Commercial anti-detect browsers

These products generally sell profile isolation, team operations, and a browser
engine distribution. Their published feature lists are broader than this
project's, and their strongest claims are also the hardest to verify.

| Product | Engine / delivery | Isolation | Fingerprint surface | Transport / network | Teams and automation | Published entry point |
| --- | --- | --- | --- | --- | --- | --- |
| **Multilogin** | Mimic (Chromium), Stealthfox (Firefox); desktop and cloud phones | Cloud profiles, encrypted storage, RBAC and audit trails | ~55 settings; engine-level Canvas/WebGL/audio/fonts, screen, timezone, WebRTC, hardware | BYO HTTP/SOCKS proxies; custom engines claim stronger transport coherence | REST API, Selenium/Playwright/Puppeteer; unlimited seats on higher plans | Free cloud profiles; paid Pro tier; API gated |
| **GoLogin** | Orbita (Chromium); Windows/macOS/Linux; Android companion | Cloud profile environments | UA, screen, languages, platform, CPU/RAM, fonts, Canvas, WebGL, AudioContext, ClientRects, WebRTC | BYO plus built-in residential/mobile/datacenter proxies; TLS not documented as user-configurable | REST API on paid plans; browser automation | 3 profiles and trial; entry paid tier |
| **AdsPower** | SunBrowser (Chromium), FlowerBrowser (Firefox); Windows/macOS; cloud phones | Per-profile containers for cookies, storage, hardware IDs, OS markers | Canvas, WebGL, audio, fonts, timezone, WebRTC, client hints, mobile sensors, ClientRects | BYO HTTP/HTTPS/SOCKS5/SSH; no bundled proxy required | Local API, RPA builder, multi-window sync; team seats | 2 free profiles; entry paid tier |
| **Dolphin Anty** | Chromium; Windows/macOS/Linux; mobile OS emulation | Isolated profile directories | 20+ parameters: Canvas, WebGL/WebGPU, ClientRects, timezone, language, geolocation, CPU/RAM, MAC, screen, media devices, WebRTC | BYO proxy; no documented TLS/JA3 customization | Local/remote API, scenario builder, team seats | 5 profiles; entry paid tier |
| **Octo Browser** | Octium (Chromium); Windows/macOS; mobile companion apps | Isolated, password-encrypted profiles; folder ACLs | UA, OS version, screen, fonts, languages, timezone, geolocation, WebRTC, CPU/RAM, renderer, canvas/WebGL/audio, ClientRects | Proxy Manager with HTTP/HTTPS/SOCKS5/SSH and WireGuard/AmneziaWG; TLS not user-configurable | API from Base; team roles; cookie robot | No free plan; trial and paid tiers |
| **Kameleo** | Chroma (Chromium), Junglefox (Firefox); desktop and Docker | On-device profiles by default; optional cloud sync | Kernel-level Canvas/WebGL/audio, fonts, screen, timezone, mobile signals; custom Firefox TLS | BYO any proxy; strongest documented TLS/JA3 story; desktop/mobile engine profiles | Local REST API and SDKs; Docker | Paid tiers; no broad free plan |
| **Undetectable** | Chromium-based; Windows/macOS only | Isolated cloud profiles | UA, OS, CPU/RAM, screen, timezone, language, Canvas/audio randomization, WebGL, fonts | BYO proxy; Chromium plus JS injection rather than a custom engine | API, Puppeteer/Playwright/Selenium, MCP server, bulk extensions | Free cloud allowance; paid tiers |

**What this table means:** the commercial category's floor is now a current
Chromium build, isolated profiles, coherent UA/client hints, canvas/WebGL/audio,
timezone and geolocation, a BYO proxy, an API, and a low-cost entry tier. Those
are table stakes, not differentiators.

### 2.2 Open-source and privacy tools

| Tool | Architecture | What it actually does | Honest limit |
| --- | --- | --- | --- |
| **Camoufox** | Patched Firefox build; Playwright/Juggler; MPL-2.0 | C++-level navigator, screen, WebGL, audio, fonts, voices, WebRTC, timezone, geolocation; coherent generated identities | Firefox-shaped TLS and no Chromium/Client-Hints parity; self-described as still under development |
| **BotBrowser** | Chromium core fork with profile bundles; MIT-style repo text, subscription-gated profiles | Deterministic Canvas/WebGL/WebGPU/audio, client hints, WebRTC, fonts, brand switching, stack-depth control | Profiles and builds are gated; practical use is commercial; host GPU/fonts still matter |
| **Patchright** | Patched Playwright driver; Apache-2.0 | Removes automation and launch-flag leaks; does not spoof fingerprint values | Still CDP/Playwright-shaped; initial scripts can have timing residue |
| **nodriver** | Async CDP client on stock Chrome/Edge | Removes WebDriver/Selenium artifacts, fresh profile, direct CDP | Fingerprint and TLS remain the host's; no value spoofing |
| **CanvasBlocker / Chameleon** | Firefox WebExtensions | Block/fake canvas, WebGL, audio, screen, UA, timezone, WebRTC, and related APIs | JavaScript shims and per-read noise leave prototype/toString/lie-pattern residue; not engine-level |
| **CreepJS / BrowserScan** | Test harnesses, not spoofers | Detect prototype lies, headless/automation artifacts, timezone/IP mismatch, leaks, and consistency | Scores are heuristics or closed-box; a passing score is not a guarantee |

The architectural line is clear:

- **engine/binary patches** can produce native-looking values;
- **automation wrappers** remove automation tells but leave the host fingerprint;
- **WebExtensions** can change page-visible values and headers, but cannot
  change the engine, TLS, HTTP/2, or native font/GPU behavior.

### 2.3 What this project actually offers

Facet 0.4.0 is a local-first browser-persona engine:

| Capability | Facet 0.4.0 |
| --- | --- |
| Local account and storage | No account, no telemetry; SQLite under `FPSPOOF_HOME`; owner-only files |
| Active identities | One active persona slot; generated personas plus explicit overrides |
| Browser delivery | Chrome/Edge MV3 extension and a dependency-free CDP launcher |
| JS surface | UA, client hints, platform, screen/DPR, hardware, WebGL, Canvas/audio seeds, Intl/timezone, geolocation, connection, orientation |
| HTTP surface | `User-Agent`, `Accept-Language`, `sec-ch-ua*` through DNR or CDP |
| Deterministic noise | Canvas/audio seeds are stable per persona |
| Proxy | HTTP/HTTPS/SOCKS4/SOCKS5; HTTP auth; authenticated SOCKS5 through a loopback relay |
| WebRTC | Local/private ICE candidates filtered; non-proxied UDP disabled when proxied; STUN can still reveal a public address |
| Public IP | Never spoofed; proxy is the only egress control this tool configures |
| TLS/JA3 | Optional external `ja3proxy` bridge in the launcher; never in the extension, never on by default |
| HTTP/2, fonts, WebGPU | Not spoofed; documented limits |
| Teams, cloud sync, concurrent profiles | Not offered in 0.4.0 |
| Mobile | Coherent as data, not as mobile input/media behavior |
| Price and license | Free, MIT, no subscription |

### 2.4 Table stakes versus differentiators

**Table stakes we do not yet match:**

- current-Chromium cadence and a browser binary under the project's control;
- concurrent isolated profiles and profile-specific cookies/storage;
- team seats, cloud sync, and a full automation API;
- native mobile emulation;
- engine diversity (Chromium plus Firefox);
- kernel/native handling of fonts, GPU, and transport.

**Differentiators we can defend:**

- local-only operation with no account or telemetry;
- deterministic, coherent personas rather than per-read noise;
- an inspectable SQLite store and plain workspace JSON;
- explicit, honest limits instead of an "undetectable" score;
- a free, MIT-licensed implementation with a CLI and CDP launcher;
- optional transport work kept outside the extension and off by default;
- a UI that exposes the difference between generated, customised, and applied
  state.

## 3. Council conflicts and decisions

| Question | Priya | Maya | Tomas | Decision |
| --- | --- | --- | --- | --- |
| Category | Privacy tool for controlled fingerprint research | Feature-competitive anti-detect browser | Narrow local engine | **A local-first browser persona engine, not an anti-detect browser.** The product does not claim anonymity or universal evasion. |
| Commercial parity | Do not chase cloud/team features | Users will compare profiles and automation | Every feature is a migration and test cost | **Do not add cloud, team, or concurrent-profile features in 0.4.0.** Put isolated profiles and profile-specific storage on the roadmap, not in this release. |
| TLS/JA3 | Never imply the extension changes TLS | Table stakes in the commercial category | Optional bridge only | **Keep the optional external `ja3proxy` bridge; keep it off by default; never claim HTTP/2 or engine-level TLS.** |
| Detection testing | No third-party score or telemetry | A live report is the best UX | Third-party integrations expand the support surface | **Keep `fps verify` as the local evidence path.** Do not add a vendor score or a network-dependent "undetectable" badge. |
| WebRTC/IP | Disclose STUN and public-IP limits | Surface egress clearly | Policy only, not identity | **Filter local/private candidates, block non-proxied UDP when proxied, and state that STUN may still reveal a public IP. No IP field.** |
| Name | Facet: coherence, not concealment | Veilmark: distinctive and memorable | Tessera: engineering tone, but collision risk | **Facet, always in a two-word lockup until clearance.** Backups: Tessera, Semblance, Veilmark. |
| Public use of "spoof" | Retire it from the product | Keep it as a technical verb if needed | Keep the package/repo identifier for compatibility | **Retire `fp-spoof` from user-facing branding; keep the distribution and 0.4.0 CLI identifiers stable.** |

### Decided position

> **Facet makes one browser report a coherent persona across JavaScript and
> HTTP headers, locally. It is a testing and privacy-research tool, not an
> anonymity tool and not a guarantee of undetectability.**

The product should lead with **coherence, locality, and verifiability**. It
should not lead with a list of spoofed fields, and it should never use
"anonymous," "untraceable," "undetectable," or "bypass" as a headline.

## 4. Roadmap implications

### Keep

- local-only storage and no telemetry;
- deterministic canvas/audio seeds;
- coherent UA, client hints, screen, hardware, locale, and WebGL data;
- the popup plus full-tab editor;
- real proxy routing and authenticated SOCKS5 relay;
- the CLI, workspace export/import, and `fps verify`;
- the optional, explicitly external TLS bridge.

### Next, in priority order

1. **Isolated launcher profiles**: separate cookie/storage trees per persona,
   with one local switch. This is the largest genuine gap to commercial tools
   and should not be faked with a second dropdown.
2. **Profile-specific proxy binding and a verification report** that compares
   observed and expected values without sending data to a third party.
3. **Local encryption for the persona store and proxy credentials**, with a
   documented threat model.
4. **A migration to `facet` as the CLI name**, retaining `fps` as an alias for
   at least one minor release.
5. **Transport research only**: document what the optional TLS bridge does and
   does not change; do not promise HTTP/2 or native font/GPU parity.

### Not planned

- cloud profile sync or team seats;
- a fake public-IP field;
- an "undetectable" score or vendor benchmark badge;
- mobile behavioural emulation claimed as real mobile hardware;
- a custom Chromium/Firefox fork in this release line;
- kernel-level anti-detection claims.

## 5. Naming

### Selected product name

# Facet

**Lockup:** **Facet Fingerprints** or **Facet Persona Engine**

**Tagline:** *Coherent browser personas, locally.*

**Why it fits:** a facet is one plane of a cut gem; the planes only make a
convincing object when they agree. That is the product thesis: UA, client hints,
screen, hardware, locale, WebGL, canvas, audio, and proxy egress have to agree.
The metaphor is craft and construction, not disguise or fraud.

**Why not `fp-spoof` publicly:** in security language, spoofing is an attack
term. A product that explicitly does not claim anonymity should not name itself
with the word for impersonation. Keep `fp-spoof` as the repository and Python
distribution identifier for compatibility; do not put it on the product surface.

### Name screening

No browser-fingerprinting or privacy-tool product called "Facet" surfaced in
the research. The word is still crowded outside the field:

- `facet.com` is used by Facet Wealth, an investment adviser;
- `facettech.com` is Facet Technologies, a managed-IT/cybersecurity provider;
- "facet" is a generic term in search and security telemetry.

This makes the bare word weak as a trademark and hard to own in search. The
decision is therefore **Facet with a two-word lockup**, not bare "Facet" on a
generic `.com`. Candidate namespaces to check before launch: `facet.sh`,
`facet.tools`, `getfacet.dev`, and `facet.build` (already in use by an unrelated
project). A formal trademark and domain clearance search is still required;
this document is not legal clearance.

### Backups and rejects

| Name | Status | Reason |
| --- | --- | --- |
| **Tessera** | Backup 1 | Excellent "one tile in a coherent mosaic" metaphor and engineering tone. Strong conflicts in privacy and identity credentials, including a Quorum privacy manager and a Tessera identity SDK. Use only with a qualifier. |
| **Semblance** | Backup 2 | Right privacy register, but "a semblance of privacy" often implies "not the real thing," and `semblance.run` already occupies local-first, zero-telemetry positioning. |
| **Veilmark** | Backup 3 | No direct product collision surfaced, but unverified. "Veil" still suggests concealment; the compound needs clearance. |
| **Masque** | Reject | MASQUE is an active IETF privacy/proxy standard, and masquerade implies false appearance. |
| **Proteus** | Reject | Crowded software brand (EDA and identity), and the shape-shifting myth reads as evasion. |
| **Persona** | Reject | Persona Identities is a major identity-verification and fraud-prevention company; the name points at the opposite product. |
| **Mirage** | Reject | A mirage is by definition not real, and the name is already used by security products. |

### Rollout

- **This pass:** product name and README/extension display are **Facet**; the
  Python package remains `fp-spoof`, the repository remains `fp-spoof`, and the
  0.4.0 command remains `fps`.
- **Next minor:** add a `facet` command alias while keeping `fps`; update the
  extension manifest name and store listing only after name clearance.
- **Later:** decide whether the distribution name should change. Do not rename
  the package, data directory, or workspace schema without a migration.

## 6. Language rules

Use:

- "coherent browser persona"
- "local-first"
- "fingerprint consistency"
- "controlled testing"
- "proxy egress"
- "known limits"

Do not use:

- "anonymous"
- "untraceable"
- "undetectable"
- "bypass"
- "fake IP"
- "TLS spoofing" for the extension

## 7. Sources

Commercial and open-source research was read on 2026-11-03. Vendor claims are
identified as such; the table is a product comparison, not an endorsement.

- https://multilogin.com/antidetect/antidetect-browser/
- https://multilogin.com/help/en_US/fingerprints-faq
- https://gologin.com/blog/anti-fingerprinting-browser/
- https://gologin.com/docs/profile-fingerprint-settings
- https://www.adspower.com/blog/how-browser-fingerprinting-triggers-account-locks
- https://dolphin-anty.com/blog/en/what-do-the-digital-fingerprint-parameters-mean-in-dolphin-anty/
- https://docs.octobrowser.net/en/profiles/browser-profile-settings/
- https://kameleo.io/glossary/tls-fingerprinting
- https://kameleo.io/blog/kameleo-vs-camoufox-vs-rayobrowse-under-the-hood
- https://geonode.com/blog/undetectable-io-review
- https://github.com/daijro/camoufox
- https://camoufox.com/features/
- https://github.com/botswin/BotBrowser
- https://github.com/Kaliiiiiiiiii-Vinyzu/patchright
- https://github.com/ultrafunkamsterdam/nodriver
- https://github.com/berstend/puppeteer-extra/tree/master/packages/puppeteer-extra-plugin-stealth
- https://github.com/kkapsner/CanvasBlocker
- https://github.com/sereneblue/chameleon
- https://github.com/abrahamjuliot/creepjs
- https://www.browserscan.net/
- https://csrc.nist.gov/glossary/term/spoofing
- https://brave.com/privacy-updates/3-fingerprint-randomization/
- https://support.mozilla.org/en-US/kb/resist-fingerprinting
- https://facet.com/
- https://facettech.com/cybersecurity/
- https://goquorum.readthedocs.io/Privacy/Tessera/Tessera
- https://semblance.run/
- https://datatracker.ietf.org/wg/masque/about/
- https://www.labcenter.com/
- https://www.businesswire.com/news/home/20260803744596/en/Persona-Named-a-Leader-in-the-2026-Gartner-Magic-Quadrant-for-Identity-Verification
- https://www.miragesecurity.ai/resources/vishing-simulator
