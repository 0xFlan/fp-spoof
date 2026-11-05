# Mission and roadmap

This file is the standing plan. Every change either moves a milestone below or
it does not belong in the repository. The bar is not "many features"; it is the
one property a persona tool can be trusted for.

## The mission

**A browser that reports a stored persona, and proves it did.**

Facet (package `fp-spoof`) changes what a site observes — user agent and client
hints, screen, hardware, WebGL, canvas and audio noise, timezone, languages,
geolocation, proxy route — and then demonstrates, in the same browser, that the
change is real and that nothing leaked.

## The niche, and why this wins it

The market is full of undetectable-browser claims (see
[`COMPETITIVE-COUNCIL.md`](COMPETITIVE-COUNCIL.md)). The winning position is not
another claim; it is the only tool whose claims are **falsifiable on your own
machine**.

> Every statement about what the browser reports is backed by a check that fails
> when the spoof leaks.

That gives one honest sentence competitors cannot copy:

> Facet scores itself. It starts the same browser twice — persona off, persona on
> — and names every check that differs from the stock engine, every trap the
> persona fails, and every realm that disagrees with the page.

Design consequences, which are requirements rather than style:

1. **No hardcoded "native" values.** A probe always compares stock and patched in
   the same binary. A whitelist baked from one Chromium build is a bug report
   waiting to happen.
2. **A failure the stock browser also has is not a regression.** It is reported
   with that note, never counted against the patch.
3. **Claims must be sourced.** A detector behaviour is only encoded once a
   published source shows it (CreepJS canvas/audio/worker modules, fp-scanner's
   realm flags, FP-Inconsistent, the UCSD canvas study). Unsourced intuition is
   noise, and noise does not ship.
4. **Coherence over randomness.** A persona is one device: headers, JavaScript,
   pixels, audio, timezone and egress agree with each other.

## Definition of done

Done is a measurement, not a feeling:

| Gate | Command | Passes when |
| --- | --- | --- |
| Unit and integration suite | `python -m pytest -q` | all green, no skips that hide a browser path |
| Fingerprint surface | `python tools/stealth_probe.py --diff` | `score 100.0`, zero failed checks, no regressions vs the saved run |
| Live persona check | `fps verify --headless` and `fps verify --extension` | every check `ok` |
| Coherence | `fps validate --json` | every stored persona `ok` |
| GUI coverage | `python tools/capability_audit.py` | `missing control ids: 0`, every CLI command mapped |
| GUI behaviour | `python tools/gui_controls_roundtrip.py` | `RESULT: PASS` |
| Release artifacts | `python tools/ci.py` | clean-tree audit passes, probe runs or says it skipped |

The audit is the spine: a milestone is finished when its claim appears as a row
in `tools/stealth_probe.py` that can fail.

## Roadmap

Each milestone is ordered so the next one is measurable. A milestone ships with
its audit row, its docs and its UI entry point — not before.

### M1 — Rendered audio carries the seed (done)

`audioSeed` only perturbed `AnalyserNode` data; `OfflineAudioContext` graphs
returned host audio. Now `AudioBuffer.getChannelData` is seeded once per buffer,
silence stays exact zeros, and three audit rows fail if that stops being true.

### M2 — Low-palette canvases stay untouched (done)

Noise now skips any draw with four or fewer colours, because a detector
whitelist compares a 2×2 render and perturbing it *is* the tell.

### M3 — The audit reaches the other read paths

- WebGL: vendor/renderer through `getParameter`, `getExtension`, debug renderer
  info, a second context, and a worker.
- Fonts: which families resolve, and whether the patch reports a plausible set.
- Screen/media: `matchMedia`, `screen.*` in a popup-sized window, DPR changes.
- Timing: no regression in `performance.now()` resolution or a 10 ms timer.

Acceptance: a new scored group with at least one trap per read path, all green on
stock-vs-patched, plus a saved-history diff showing no regression.

### M4 — An agent can see what the tool sees (done)

A skill and one stateless command, no server: `skill/facet/SKILL.md` says how to
work here, and `fps brief` prints the mission, the done gates, the last audit
score with its failing rows, and the commands that observe.

Acceptance: `tests/test_brief.py` green; `fps brief` names the failing rows from
the saved audit; the skill ships in the tree; the advanced page shows both entry
points.

The other half of agent visibility is driving, not reading: `fps browse` keeps
one browser alive across commands, so an agent takes `snapshot`, acts with
`click`/`type`/`key`, and reads again. It applies the persona before the first
navigation through the same helper the launcher uses, never enables the console
domain (the CDP tell a stock Playwright attach leaves), and reports a block with
its vendor instead of retrying it.

### M5 — Persona drift and reuse

A persona is a *device identity over time*: the same name must keep reporting the
same values across sessions, browser restarts and launcher vs extension, and
different names must not collide. Acceptance: a persistence test that starts the
same persona three times and compares the full audit payload, hash-equal.

### M6 — Egress and route coherence

Headers, JavaScript, timezone and IP belong to one device. The proxy path today
reports divergence (`fps egress`); it does not yet fail the audit. Acceptance:
the audit gains a route group that fails when the observed egress country
disagrees with the persona's timezone, skipped loudly when no proxy is set.

### M7 — The release

`tools/ci.py` green on a clean tree, `DIST_ARTIFACTS.md` refreshed, CHANGELOG
complete, README tables matching observed output, version bumped once.

## AI: a skill and a command, not a server

Three shapes were considered for "connect an AI for a brainstorm with agents":

| Shape | Verdict |
| --- | --- |
| Stdio MCP server | Rejected. It is a process to keep running and a protocol to keep compatible, for actions that are already one shell command each. |
| Hosted API | Rejected. Personas must match *this* browser and *this* egress; a hosted generator cannot see either, and uploading a fingerprint is the opposite of the product. |
| **Skill + stateless commands** | **Chosen.** A markdown skill states the loop and the rules; `fps brief`, `fps validate --json`, `fps verify --json`, `fps browse` and the scored audit supply the observation. Nothing runs between calls, and a human can reproduce every result by hand. |

`skill/facet/SKILL.md` is the skill. The loop it describes:

1. `fps brief --json` — the bar, the done gates, the last score, the failing rows.
2. Read a failing row; it is the specification.
3. Change one thing.
4. `python tools/stealth_probe.py --save artifacts/stealth --diff` — score and regression.
5. Keep it if the score rose and nothing regressed; otherwise revert.

A proposal that cannot move a row does not ship. The GUI's **Work with an AI**
card copies the brief command and the skill path.

## Working rules

- Verify against published sources before encoding a detector claim; the
  researcher pass is the judge, and the audit is the gate after it.
- A probe traps a *self-consistency* property a real browser has. If stock fails
  it too, report it and move on.
- Never widen a check to make it green. Fix the cause, or record the limit.
- Every claim in a doc matches observed output on a named machine; where it
  cannot be observed, the doc says so.
