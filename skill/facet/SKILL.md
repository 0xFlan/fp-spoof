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

`fps verify` and the audit are the only slow steps (browser starts). `validate`
and `brief` are instant, so use them while editing.

## Browsing as the persona

When the task is *doing something on a site* rather than changing this repo, use
the browsing session. It is the same browser a person would use, with the
persona applied before the first navigation.

```bash
fps browse open --persona NAME --url URL   # headful: headless is itself a signal
fps browse snapshot                        # text, refs (e4), and any block
fps browse click e4
fps browse type e2 "text" --submit
fps browse shot page.png
fps browse close
```

A block is reported, never argued with. If the page names a vendor, clear the
challenge in the visible window and run `fps browse wait --until free`; if it
names a refusal or a rate limit, the answer is the site's API or an account, not
a new user agent. Do not retry a wall with a different persona -- that is the
failure mode this project exists to avoid.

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
