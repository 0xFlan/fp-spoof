---
name: facet
description: Work on the Facet (fp-spoof) persona browser — read the current audit score, change one thing, and re-run the scored fingerprint audit. Use when the task concerns browser fingerprints, anti-detection, persona coherence, or extending this repository.
---

# Facet

Facet makes a browser report a stored persona — user agent and client hints,
screen, hardware, WebGL, canvas and audio noise, timezone, languages, proxy route
— and then proves, in the same browser, that the change is real and that nothing
leaked.

The bar: **every claim about what the browser reports is backed by a check that
fails when the spoof leaks.** A change that cannot move a row of the audit is not
ready.

## Start here

```bash
fps brief --json        # mission, done gates, last score, failing rows, commands
fps brief              # the same, for a human
```

`fps brief` reads `artifacts/stealth/latest.json`. If it says no audit is saved,
run the audit first:

```bash
python tools/stealth_probe.py --save artifacts/stealth --diff
```

It starts the same browser twice — persona off, then on — and scores descriptor
shape, canvas, audio and realm agreement. `--diff` compares with the previous
saved run. A trap the stock browser also fails is reported with that note and is
not attributable to the patch.

## The loop

1. `fps brief --json` — read the score and the failing rows. A failing row is the
   specification: it names what a real browser does that the patched one does not.
2. Change **one** thing.
3. `python tools/stealth_probe.py --save artifacts/stealth --diff` — did the row
   go green, and did anything regress?
4. Keep it only if the score rose and nothing regressed. Otherwise revert.
5. Add the claim as an audit row so it cannot silently regress later.

## Commands that observe

| Command | Needs | Gives |
| --- | --- | --- |
| `fps brief [--json]` | nothing | mission, done gates, last audit, commands |
| `fps validate NAME --json` | nothing | coherence errors and acceptance score for a stored persona |
| `fps verify --browser chrome --platform windows --json` | Chrome | live browser vs persona, check by check |
| `fps verify --extension --name NAME --json` | Chrome | the same with the unpacked extension mounted |
| `python tools/stealth_probe.py --diff` | Chrome | the scored surface audit (shape, canvas, audio, realm) |
| `fps gen --browser chrome --platform windows` | nothing | a new coherent persona |
| `fps agent --persona NAME --render --json URL` | Chrome | a page fetched as that persona, with `blocked` reported |
| `fps browse open --persona NAME --url URL` | Chrome | a persona browser that stays up for a sequence of steps |
| `fps browse snapshot` | a session | the text, interactive refs and any vendor block |
| `fps browse click e4` / `type e2 "text"` | a session | one trusted input action, then the current url |
| `fps browse evade` | a session | the old and new route, the block before and after; used for 403/429 |
| `fps browse stream` | a session | the media URLs the page requested; `--play` opens the first via the route |
| `fps browse solve` | a session | the widget that was clicked and whether the token landed |
| `fps browse swap` / `wipe` | a session | a new device *and exit IP* at the same url / an emptied jar |
| `fps pool add URL...` / `assign --all` | proxy URLs | the route pool the personas claim exits from |
| `fps egress NAME --browser SESSION` | a session | the page-visible IP and any leaking ICE candidate |
| `fps autostart status` | nothing | whether the login supervisor is installed and running |

`fps verify` and the audit are the only slow steps (browser starts). `validate`
and `brief` are instant, so use them while editing.

## Browsing as the persona

When the task is *doing something on a site* rather than changing this repo, use
the browsing session. It is the same browser a person would use, with the
persona applied before the first navigation.

```bash
fps browse open --persona NAME --url URL   # headful: headless is itself a signal
fps browse open --fresh --browser chrome --platform mac --url URL
                                           # no persona in hand: draw and store one
fps browse watch                           # wait until the keeper holds the persona
fps browse endings                         # what this session's last browsers did, and what it cost
fps browse snapshot                        # text, refs (e4), and any block
fps browse find "sign in"                  # refs whose label, value or href match
fps browse click e4
fps browse type e2 "text" --submit
fps browse select e5 "Germany"             # choose an <option> by value or label
fps browse back                            # one page back in the tab's history
fps browse shot page.png
fps browse evade                            # 403/429: same device and jar, another exit
fps browse stream --play                    # list media; play the first through the route
fps browse solve                            # click the widget's own checkbox / hold its slider
fps browse wipe                             # same persona, empty jar, same page
fps browse swap                             # different device, fresh profile, same page
fps browse close
```

A block is reported, never argued with. A challenge widget is cleared with
`fps browse solve`: it clicks the checkbox itself and only reports `cleared`
when the site's token is in the DOM; an image grid needs `FPS_CAPTCHA_KEY` (a
solving service) or a person at the visible window plus `fps browse wait --until
free`. If the page names a refusal or a rate limit, the answer is the site's API
or an account, not a new user agent. `browse evade` is the exception for a
`403`/`429`: it keeps the device and moves only the exit. Do not retry a wall with a different
persona -- that is the failure mode this project exists to avoid.

Buying twice from the same shop means two different shoppers: `fps browse swap`
closes the session with the profile deleted, moves to a persona no other session
holds, claims it a fresh exit IP from the route pool, and reopens the URL. Use
`--persona NAME` only to pin the move, `--keep-route` for a shop that pins the
session to its first IP. `wipe` alone keeps the device and the IP and drops
cookies and storage, which is what a second cart on the same site needs.

The route pool is what makes the IP rotate with the device: `fps pool add URL...`
probes provider URLs (dead ones are not issued; credentials live only in
`~/.fp-spoof/proxies.txt`, mode 0600). Without a free route `swap` says
`route_warning` and keeps the old IP instead of leaking to the host's address.
Verify with `fps egress NAME --browser SESSION`: it reads the page-visible IP
through the live browser and lists ICE candidates (`leaks` names a LAN address
or an exit that is not the route's).

Sessions survive on their own once `fps autostart install` is in place (a login
job runs `fps browse supervise --wait`, reopening a dead browser on its profile
and URL). Check it with `fps autostart status` before blaming the network.

## Pick the path before you pick a verb

| The job | The verb | What comes back |
| --- | --- | --- |
| Read a page | `fps agent URL` | status, body, `robots.txt` compliance, `blocked` |
| Read past an address block | `fps agent --persona NAME --render --evade URL` | retries 403/429 on the next route |
| Read a page that builds itself with script | `fps agent --persona NAME --render URL` | the rendered HTML, title, final URL |
| Do something on a site | `fps browse ...` | a real browser that keeps its profile between commands |
| Prove the identity is intact | `fps verify` or the eval below | check by check, with the rule names |

`fps agent` is polite by construction: it declares itself, reads `robots.txt`,
spaces requests per host, honours `Retry-After` and revalidates with `ETag`. Use
it first. Reach for `--persona` when a host refuses the declared client for the
shape of the request rather than its behaviour, and for `fps browse` when the task
needs a session: a login, a form, a page that only works after script runs.

## Prove the persona is still there

A session is worth nothing if the identity quietly stopped applying, and it can:
one live run reported every check as applied while the page saw the stock
browser. One call tells you which browser the page is looking at:

```bash
fps browse eval "JSON.stringify({prelude: typeof window.__FPS_PERSONA__, screen: [screen.width, screen.height], avail: [screen.availWidth, screen.availHeight], inner: [innerWidth, innerHeight], outer: [outerWidth, outerHeight]})"
```

`prelude` must be `"object"`. If it is `"undefined"` the page is the stock
browser and every value after it is the real device: stop and report that, do not
act on the reading. `avail` smaller than `screen`, and `outer` at least `inner` on
desktop, are the two relations a page can check without knowing the device.

## Live detector pages

The pages that publish their own verdict are how a persona is seen from outside.
Open a session and read them in order:

| Page | What to read | What good looks like |
| --- | --- | --- |
| `https://bot.sannysoft.com` | plugin, WebDriver, language and window rows | `WebDriver (New) missing (passed)`, the persona's plugin count, `wInnerWidth <= wOuterWidth` |
| `https://browserleaks.com/client-hints` | the `Sec-CH-UA*` values | the same version, platform and platform version the persona carries |
| `https://abrahamjuliot.github.io/creepjs/` | the FP ID and its consistency sections | no `failed` row that names our patch; a trap the stock browser also fails is not ours |
| an ordinary article page | title and body | content, not a wall |

Record what the page said. A detector site returning `502` is the site being
down, and is reported as that rather than as a persona problem.

## Rules

- **Never report a score you did not run.** Quote the command and its output.
- **No hardcoded "native" values.** Compare stock and patched in the same binary;
  a whitelist from one Chromium build is a future bug.
- **Do not widen a check to make it green.** Fix the cause, or record the limit
  in the doc and the CHANGELOG.
- **Source detector claims.** Published evidence only (CreepJS canvas/audio/worker
  modules, fp-scanner realm flags, FP-Inconsistent, the UCSD canvas study).
  Unsourced intuition is noise and does not ship.
- **Coherence over randomness.** A persona is one device; if the user agent says
  Windows, the platform, client hints, fonts and timezone agree.
- **Ask before anything destructive.** Deleting personas, resetting edits and
  rewriting the mirror are user decisions.

## Where things are

| Path | What |
| --- | --- |
| `docs/MISSION.md` | mission, done criteria, roadmap and the reasoning |
| `tools/stealth_probe.py` | the scored audit; `--save`, `--diff`, `--json` |
| `tools/sync_audit.py` | publishes the last score to the extension page |
| `extension/src/patch.js` | the page-world patch: descriptors, canvas, audio, worker |
| `launcher/launch.py` | CDP launcher, persona injection and `verify_persona` |
| `fpr/` | persona generation, agent fetch layer, geo, proxies |
| `tests/` | the suite; live browser tests skip when no Chrome is installed |

## Reporting

Say what you ran, what it printed, and what you did not verify. A change described
as "should fix" is not a result; "row `canvas.content_is_noised` went from delta 0
to 5988, score 128/128" is.
