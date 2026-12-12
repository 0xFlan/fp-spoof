# Automated browsing with `fps agent`

`fps agent` is a small, dependency-free HTTP client for scripts and agents
that need to read pages on the web. It exists because most automated traffic is
refused for reasons that have nothing to do with fingerprinting: it hammers a
host, ignores `robots.txt`, retries a `429` immediately, and arrives with a
browser user agent that claims to be a person.

## What it does

| Behaviour | Detail |
| --- | --- |
| Client identity | Sends `Facet-Agent/0.4 (+repository URL)`. `--user-agent` overrides it; `--persona NAME` sends a stored persona instead. |
| Persona identity | With `--persona`, the request carries that persona's `User-Agent`, `Accept-Language`, `sec-ch-ua*` client hints (Chrome and Edge personas, HTTPS only, as a browser sends them), and its proxy route. |
| Proxy route | `http`, `https`, and `socks5` proxies work, including SOCKS5 with a username and password; the credentials stay in this process. |
| Rendered pages | `--render` loads the URL in a real browser with the persona applied, so pages that build themselves with JavaScript return their actual DOM. |
| `robots.txt` | Fetched once per origin, cached for an hour, and obeyed before each request, including `Allow`/`Disallow` longest-match and `Crawl-delay`. |
| Spacing | One request per host per `--delay` seconds, or the site's `Crawl-delay` if that is longer. |
| Retry | `429`, `502`, `503`, `504` are retried up to three times, waiting the site's `Retry-After` when it sends one, otherwise an exponential backoff with jitter. A refusal (`401`, `403`, `407`) is never retried. |
| Revalidation | `ETag` and `Last-Modified` are stored, so a repeat visit sends a conditional request and accepts `304` instead of downloading the page again. |
| Block detection | A challenge page (`CAPTCHA`, "checking your browser", "verify you are human", …) is reported as `blocked` and the client stops. |
| Cache | Bodies and validators live in `$FPSPOOF_HOME/agent-cache` (`0600` files inside a `0700` directory). `--no-cache` keeps everything in memory. |

## Usage

```bash
fps agent https://example.com/page
fps agent --delay 2 --json https://example.com/a https://example.com/b
fps agent --out ./pages https://example.com/page
fps agent --ignore-robots http://localhost:8000/   # skip the robots check

# Send a stored persona: user agent, client hints, languages and its proxy.
fps agent --persona chrome-windows-0000 https://example.com/page

# A site that only answers a browser: run the page and keep the DOM.
fps agent --persona chrome-windows-0000 --render --out ./pages https://example.com/app
fps agent --persona chrome-mac-0000 --render --wait 2 --json https://example.com/app
```

Each URL prints one line:

```
200   12.4 KB  fresh   https://example.com/page
304    0.0 KB  cached  https://example.com/page
```

The JSON form returns, per URL: `status`, `ok`, `blocked`, `reason`, `bytes`,
`content_type`, `from_cache`, `revalidated`, `attempts`, `waited`, `identity`,
`notes`, and `text`. With `--render` it also carries `title` and `final_url`,
and `bytes` counts the rendered HTML that `--out` writes.

`identity` names the persona, browser, platform and proxy route the request
actually used, so a refusal can be attributed to a route rather than guessed at.

Exit status is `0` when every URL was fetched (from the network or a validated
cache), `1` when any URL was refused or blocked, and `2` for a URL that is not
`http(s)`, an unknown persona, a proxy that cannot be used, or a `--render` run
the browser could not complete.

## Two identities

A request can say who it is in two different ways, and they are not
interchangeable.

**The declared client** (the default) sends `Facet-Agent/0.4 (+repository URL)`.
That is honest, and it is what a site can allow on its own terms: it appears in
the access log under a name the operator can search for, and it links to a page
that explains the behaviour.

**A persona** (`--persona NAME`) sends the identity that `fps gen` stored: the
same user agent, language list and client hints the extension or the launcher
would send, over the same proxy route. This exists because an automated client
is often refused for the shape of its request rather than for its behaviour — a
header set that no browser produces is a cheap signal to filter on, and a
persona's header set is a real one.

The two layers still have to agree, and `--persona` is what makes them agree:
use the same persona here that the launcher uses, and the request headers,
JavaScript values and egress address belong to one device.

## Rendered pages

`--render` is the second half of the same idea. A plain request gets the
server's HTML; a page that fetches its own data, or that will not serve content
until a script has run, returns an empty shell to any HTTP client. `--render`
starts the browser the launcher uses, applies the persona before the first
navigation, waits for load (plus `--wait` seconds for late content), and returns
`document.documentElement.outerHTML` together with the navigation status and
title.

`--render` needs `--persona`, because the point is that the browser carries the
identity. It is slower than a plain fetch on purpose: one browser start per run,
not per URL.

## What still differs from a person

These are the honest limits of the plain client, and they are why `--render`
exists:

- TLS and HTTP/2 fingerprints are whatever Python's `ssl` module negotiates. A
  persona changes headers, not the ClientHello. The browser path changes the
  ClientHello by being a browser.
- `Connection: close` is sent, because each request is one connection.
- A page that needs JavaScript to have content will look empty. Use `--render`.
- `fps agent` reports a challenge page instead of solving it; the browser path
  clears a widget with `fps browse solve`. `--evade` retries a `403`/`429` on the
  next free route before giving up; a challenge needs `--force` on `browse evade`
  because it can be the browser rather than the address.

## Why this is the useful part

A site that is willing to serve an automated client will usually do so when the
client behaves predictably: it respects `robots.txt`, spaces its requests,
honours `Retry-After`, and asks for only what changed. Those are the failures
that turn an allowed client into a rate-limited one. `--persona` and `--render`
cover the other half: a request whose shape matches the device it claims to be,
and content that only exists after a browser has run the page.

## Driving a browser: `fps browse`

Fetching answers "what does this URL say". Doing something on a site is a
sequence -- read, decide, click, type, read again -- so a browsing session keeps
one real Chrome alive and lets each command attach to it.

```bash
fps browse open --persona chrome-mac-0000 --url https://example.com
fps browse open --fresh --browser chrome --platform mac --url https://example.com
                           # one call for an agent: draw, score, store, open
fps browse snapshot        # {url, title, status, text, elements[], frames[], blocked}
fps browse find "sign in"  # refs whose label, value or href contains the text
fps browse click e4        # ref from snapshot, or any CSS selector
fps browse type e2 "hello" --submit
fps browse select e5 "Germany"   # an <option> by value or visible label
fps browse back            # one page back in the tab's own history
fps browse read            # visible text only, for a long page
fps browse key Enter
fps browse scroll 800
fps browse eval "document.title"
fps browse shot page.png
fps browse wait --until free --timeout 120
fps browse evade           # 403/429: same device and jar, next free exit, retry the page
fps browse go URL --evade  # do that inside one navigation
fps browse stream --play   # list the page's media; start the first through the route
fps browse solve [--timeout 20] [--no-service]
                           # click the widget's own checkbox, hold a slider; with
                           # FPS_CAPTCHA_KEY an image grid goes to a service
fps browse wipe [--origin https://shop.example]
                           # drop cookies, storage, service workers and cache
fps browse swap [--persona NAME] [--blank]
                           # throw the profile away, move to an unused device,
                           # reopen the same page: a different shopper in one step
fps browse state           # sessions that are still running; exits 1 if a keeper is failing
                           # `costing_writes` names profiles whose recent endings lost writes twice
fps browse endings --session work
                           # the last endings recorded for the session, newest last
fps browse restart         # replace a dead or wedged keeper; browser and tabs stay
fps browse watch           # block until the keeper holds the persona; exits 1 if it cannot
fps browse supervise --for 60  # replace keepers that die or wedge, reopen a dead browser
                               # a reopen carries the `previous` warning an `open` would give
fps browse close [--purge] [--timeout 5]
                               # ask Chrome to close, so it writes its profile; signals only if it will not
fps pool add URL...            # provider URLs, each probed; dead ones stay out
fps pool assign --all          # give route-less personas a free exit
fps egress NAME --browser work # what the live page exits from, plus ICE candidates
```

| Property | What it does |
| --- | --- |
| Process model | Chrome is started detached and outlives the command that started it. Each verb attaches over Chrome's loopback DevTools port, acts, and exits. There is no server of ours and nothing to keep compatible; a login job (see `fps autostart`) may run the supervisor loop, which is a client too. |
| Persona | Applied before the first navigation and re-applied on every attach, by the same call list the launcher uses. `Page.enable` is sent first: without it `Page.addScriptToEvaluateOnNewDocument` answers with an identifier and installs nothing, which a live session proved by reporting `typeof window.__FPS_PERSONA__` as `undefined` while every command succeeded. CDP emulation belongs to the session that sent it, so a command that skipped this would read the browser's real user agent -- which is exactly how the bug was found. The profile lives under `$FPSPOOF_HOME/sessions/<name>/profile`, so a login survives `close` and the next `open`. |
| Protocol hygiene | `Runtime.enable` is never sent. The console-preview side effect that once made it a giveaway was removed in V8 in May 2025 (Chrome 137), so it is no longer the tell it was -- but a page can still watch the command arrive, and `Runtime.evaluate` works without it. What remains observable is per-command, not per-transport. |
| Window | Visible by default. `--headless` exists for automation but is a documented signal, so it is not the default here. |
| Input | `click` moves the pointer in steps before pressing, and `type` sends one key event per character, so the events come through the browser's input pipeline rather than as synthetic page events. |
| Choosing | A native `<select>` opens an operating-system menu that CDP cannot click, so `select` sets the value and fires `input` and `change`, which is what the control itself does. A miss lists the options instead of failing blind. |
| Finding | `find` matches a query against every interactive element's label, value, href and role, so a step names a ref instead of paging through 300 entries. |
| History | `back` walks the tab's own history entries through CDP, so it works where a page's own back button does not exist. |
| Blocks | `snapshot`, `go` and `read` report `blocked` with the vendor that served it (Cloudflare, DataDome, Akamai, PerimeterX, Imperva, hCaptcha, reCAPTCHA) and what the honest next move is. A CAPTCHA widget on a page that otherwise has content is reported as a widget, not as a wall. `evade` (or `go --evade`) moves a 403/429 to another exit instead of retrying the same address, and cools the refused route for that host for 30 minutes. |
| Clearing a check | `solve` aims a pointer at the checkbox inside the widget's frame (the frame's box is measured, the checkbox found in an isolated world, the click dispatched at page coordinates), presses and holds on PerimeterX and DataDome, and reports `cleared` only when the site's own response token is in the DOM. An image grid needs eyes: with `FPS_CAPTCHA_KEY` and `FPS_CAPTCHA_PROVIDER` (2captcha, capsolver or anticaptcha) the sitekey and URL go to that service and the token is written back. |
| Forgetting | `wipe` drops cookies, cache, localStorage, IndexedDB, CacheStorage, service workers and trust tokens per origin, then reloads, and reports what survived. It is the answer to "same persona, new shopper". |
| Media | `stream` reloads the page, watches `Network.responseReceived` and the resource timeline for `m3u8`/`mpd`/`mp4`/`webm`, and lists them. `--play` starts the first playlist in mpv, ffplay or vlc through the session's route and UA, detached with a log, because a live stream outlives a command. |
| Attaching elsewhere | `open` prints the browser-level `cdp` URL, for a framework that insists on driving the browser itself. The signal is in which CDP commands get sent, not in which transport carries them: a stock Playwright/Puppeteer attach enables the console, injects scripts named with a `//# sourceURL`, and relies on launch flags a person's Chrome never had. The `browse` verbs send navigation, input and emulation only. |

### Why the window is visible and the profile is kept

Two choices here come from measurement rather than convention. A 2026 study of
agent traffic found two agents with nearly identical interaction traces scoring
0.1--0.3 against a pass on reCAPTCHA v3, and traced the gap to the environment:
the passing one ran in a real profile with cookies, history and extensions, the
failing one in a clean, instrumented browser
(<https://arxiv.org/html/2607.18659v1>). That is why a session keeps
`sessions/<name>/profile` across `close`, and why the window is visible by
default: `--headless` is a documented signal, and `close --purge` discards the
one asset that most reliably separates a browser from a driver.

The same studies are why the persona is never "hardened" by randomising more.
Evasive traffic that gets through is frequently internally inconsistent -- an
iPhone user agent without touch support, screen sizes no device ships -- and
when the same authors added coherence rules, evasion fell by roughly half at a
97% true-negative rate (<https://dl.acm.org/doi/pdf/10.1145/3730567.3732919>).
Coherence is the product; more noise is not.

### Buying again without being recognised

A kept profile is right for one shopper and wrong for a second purchase from the
same shop. `swap` is the one command for that: it closes the session with the
profile deleted, picks a persona no other live session is using (least-used
first, same platform), and reopens the page. The user agent, screen, GPU, canvas
noise, fonts and cookie jar are all new, so the next checkout sees a first-time
visitor on a machine it has never met. `--blank` opens empty instead of restoring
the URL; `--keep-profile` keeps the old jar on disk for a later return.

Guard signals are inside the profile: cookies, `localStorage`, IndexedDB,
CacheStorage, service workers, and Cloudflare's trust tokens. `swap --keep-profile`
alone does not disturb them, which is why the default is to delete. `wipe` is the
same forgetting without a new device, useful between two carts on the same site.

The exit address is a join of its own: a new device on the same IP is a smaller
change than the user agent suggests. `swap` therefore claims a free route for the
incoming persona and releases the old one. With the pool spent it keeps the old
IP and returns `route_warning` rather than falling back to the host's address;
`--keep-route` does that on purpose for a shop that pins a session to its first
IP, and `--reroute` also replaces a route the incoming persona already carries.
`fps egress NAME --browser SESSION` fetches the page-visible address through the
live browser and reports private ICE candidates -- the check that the route was
actually applied and the LAN did not leak around it. `--no-route` on `open
--fresh` and `gen` leaves the persona route-less when none should be claimed.

Fingerprints seen by the site are the ones the persona draws. Two sessions on one
machine cannot share a canvas hash, a WebGL renderer string or a screen, because
each session has its own persona and each profile its own storage.

### Keeping it running

```bash
fps autostart install   # a launchd agent (macOS) or user systemd unit (Linux)
fps autostart status    # installed / running, with the log paths
fps autostart remove
```

The job runs `fps browse supervise --wait`, which starts before any session and
stays up: a session opened later is picked up, a dead browser is reopened on its
own profile and last URL, and a wedged keeper is replaced around the browser. It
is installed for the current interpreter and home, so moving the checkout means
installing again.

### What it refuses to pretend

- **No claim that a click beats a challenge.** The checkbox is clicked and the
  token is read back; a widget that stays up is reported as still there. Image
  grids are only as good as the paid service behind them.
- **No header-only fixes for a refusal.** A `403` from a bot manager is a
  decision about the route and the account, and re-sending it with another
  persona is the behaviour that gets a range blocked.
- **No TLS bridge.** The optional uTLS bridge is a launcher feature; a browsing
  session uses Chrome's own network stack, which is the point of using a browser.
- **No SOCKS5 credentials in a session.** A relay has to outlive the command;
  run `fps relay NAME` and point the persona at its loopback port.
