# A Safari persona at sannysoft and creepjs

Read on 2026-11-07 through the stored `safari-mac-0000` persona, each page in one
held CDP session (`launcher.launch()`), so every value was measured while the
persona was applied. The first creepjs attempt used `fps browse` and is kept at
the bottom as a warning: it was invalid, and it looks exactly like a working
reading.

## bot.sannysoft.com — 58 rows, the ones that carry information

```
Test Name | Result
WebDriver (New) | missing (passed)
WebDriver Advanced | passed
Plugins Length (Old) | 0
Plugins is of type PluginArray | failed
WebGL Vendor | Google Inc. (Apple)
WebGL Renderer | ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)
PHANTOM_UA | ok | { "userAgent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)
  AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15" }
PHANTOM_LANGUAGE | ok | { "languages": [ "en-US", "en" ] }
PHANTOM_WINDOW_HEIGHT | ok | { "wInnerHeight": 900, "wOuterHeight": 900,
  "wOuterWidth": 1600, "wInnerWidth": 1600, "wScreenX": 22, "wPageXOffset": 0,
  "wPageYOffset": 0, "cWidth": 1584, "cHeight": 1580, "sWidth": 1600,
  "sHeight": 900, "sAvailWidth": 1600, "sAvailHeight": 875, "sColorDepth": 24,
  "sPixelDepth": 24, "wDevicePixelRatio": 1 }
HEADCHR_CHROME_OBJ | ok | {}
HEADCHR_PLUGINS | ok | { "plugins": [] }
VIDEO_CODECS | ok | { "h264": "probably" }
Canvas1 | Hash: 182958282
Canvas5 (iframe) | Hash: 182958282
```

Automation is not exposed: `WebDriver (New) missing (passed)` and
`WebDriver Advanced passed`, with sixteen Selenium attribute probes clean. The
window relations hold: inner never exceeds outer, `sAvailHeight` 875 is less than
the 900 screen, and the five canvas hashes agree across iframes.

Three rows are not clean:

- **`Plugins is of type PluginArray | failed`.** Real Safari and real Chrome both
  pass this. `navigator.plugins` here is a plain array (`{ "plugins": [] }`), so
  the `instanceof` check against the native `PluginArray` interface fails. That is
  the patch showing, not the persona.
- **`WebGL Renderer | ANGLE (Apple, ANGLE Metal Renderer: Apple M2 …)`.** ANGLE is
  Chromium's graphics translation layer. Safari on macOS reports an Apple GPU
  without ANGLE, so a Safari user agent beside an ANGLE renderer is a pairing no
  engine produces.
- **`Chrome (New) | present (passed)`** in the browse-mode reading of the same
  persona: `window.chrome` exists, and Safari has no `window.chrome` at all.

`wDevicePixelRatio: 1` beside an Apple-silicon renderer is worth a decision: every
Apple-silicon Mac drives a Retina display at 2.

## abrahamjuliot.github.io/creepjs — the page and its worker disagree

CreepJS prints one block per context, and the difference between them is the
finding:

```
WebRTC3ad11a07
host connection:
candidate:389813166 1 udp 1677732095 <the machine's real IPv6 address, redacted>
  typ srflx raddr :: rport 0 generation 0 ufrag QwvL network-cost 999
foundation/ip:
type & base ip: 389813166
```

```
Headless1fcaa96a
chromium: true
50% like headless: b6eeeb37
33% headless: a427e0b8
40% stealth: 8899713b
```

```
Resistancecb2fa7cd
privacy: unknown
security: unknown
mode: unknown
extension: c628b62c
```

The page frame holds the persona — its WebGL block reads
`ANGLE (Apple, ANGLE Metal Renderer: Apple M2 …)`, and `Screen2e5abd7b` reads
`screen: 1600 x 900`, `avail: 1600 x 875`, `touch: false`, `depth: 24|24`,
viewport 1600/900.

The **service-worker block** does not:

```
ServiceWorkerGlobalScope
Worker15fbbb13
lang/timezone:
en-US (1 US dollar)
America/Denver (420)
confidence: high
gpu:
Google Inc. (Apple)
ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)
userAgent:
ua reduction
Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko)
  Chrome/156.0.0.0 Safari/537.36
device:
Mac (MacIntel)
macOS Catalina
cores: 10, ram: 16
userAgentData:
Google Chrome 156 (156.0.8078.81)
macOS 26.6.2 arm_64
```

Same browser, same second, two identities: a Safari user agent in the page and
`Chrome/156.0.0.0` with `navigator.userAgentData` in the service worker, and the
physical GPU (M4) where the page says M2. `Emulation.setUserAgentOverride` and the
injected script apply to the page target; a service-worker target receives
neither. The timezone and language do agree (`America/Denver`, `en-US`), so only
the parts that come from the page target are missing.

A page-created dedicated worker is not affected the same way: under the held
session it inherited the override.

```
{"ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15
  (KHTML, like Gecko) Version/18.0 Safari/605.1.15",
 "uad": "undefined", "platform": "MacIntel", "tz": "America/Denver", "cores": 12}
```

`uad: undefined` is not evidence of anything: `WorkerNavigator` has no
`userAgentData` property in any engine.

WebRTC exposes the machine's real IPv6 address through STUN candidates in both
contexts, so a page can read the origin network behind the persona.

## The invalid attempt, and why it looked fine

The first creepjs reading was taken through `fps browse open`, a 40-second wait,
then `fps browse eval`. It reported Chrome everywhere:

```
userAgent: Mozilla/5.0 … Chrome/156.0.0.0 Safari/537.36
userAgentData: Google Chrome 156 (156.0.8078.81), macOS 26.6.2 arm_64
gpu: ANGLE (Apple, ANGLE Metal Renderer: Apple M4 …)
lang/timezone: en-US, America/Los_Angeles (480)
```

That is the stock browser, not the persona. `fps browse` re-applies the persona on
every attach and CDP emulation dies with the socket that sent it (the comment in
`browse.py` says so), so a page that computes asynchronously is measured while
nothing is applied. A page whose checks run during load, like sannysoft and
browserleaks, reads the persona correctly; CreepJS does not, and its numbers are
steady enough to be believed.

## After the fix

Re-read on 2026-11-07 with the same persona, one held session. The creepjs worker
block now reads:

```
SharedWorkerGlobalScope
Worker454ca3dc
lang/timezone:
en-US (1 US dollar)
America/Denver (420)
confidence: high
gpu:
Google Inc. (Apple)
ANGLE (Apple, ANGLE Metal Renderer: Apple M4, Unspecified Version)
userAgent:
Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 ...
```

and the page text contains no `Google Chrome`, `userAgentData` or `Chrome/1` line
at all. An ICE gather on a page loaded after the persona is applied returns zero
candidates; the same gather with the guard off returns four, including
`75.58.123.100 typ srflx`.

Two measurements that were wrong on the way here, kept so they are not repeated:

- A gather on `about:blank` returned the public address even with the guard on.
  That document exists before `Page.addScriptToEvaluateOnNewDocument` installs
  the patch, so neither the guard nor the switch was present in it.
- With the guard off, `--force-webrtc-ip-handling-policy=disable_non_proxied_udp`
  on the command line returned the same four candidates as without it, so on an
  unmanaged Chrome 156 the switch changes nothing.

The GPU difference recorded here as open is closed. The reading above no longer
contains `Apple M4` anywhere: the WebGL block lists
`ANGLE (Apple, ANGLE Metal Renderer: Apple M2, Unspecified Version)`, and a
worker's `getParameter(37445)`/`getParameter(37446)` returns the persona's vendor
and renderer as well. The worker probe used a page-created worker, whose body is
serialised from the same `workerContext` a service-worker target runs.
