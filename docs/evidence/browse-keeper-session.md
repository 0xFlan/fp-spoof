# A browsing session's keeper, measured in a headful window

A `fps browse` session runs one command per process. Emulation belongs to the
CDP session that sent it, so before the keeper existed a page that computed
after a command returned read the stock browser. This reading was taken after
the keeper and its drift check landed, on a headful Chrome whose window was
resized to 1100x700 while the persona's screen is 1600x900, so the emulated
viewport cannot be confused with the real window.

- when: 2026-11-07, 11:25 PST (19:25Z)
- browser: Chrome/156.0.8078.81
- persona: `safari-mac-0000` (screen 1600x900, timezone America/Denver)
- session: `fps browse open --session kheadful --persona safari-mac-0000`,
  then one attach-read-close per line, as a command does

```
real window (CDP bounds)                 {"width": 1100, "height": 700}
page keeps the persona                   {"ua":"ecko) Version/18.0 Safari/605.1.15","tz":"America/Denver","screen":[1600,900],"avail":[1600,875],"inner":[1600,900],"prelude":"object"}
timer fired, nothing attached            "{\"ua\":\"ecko) Version/18.0 Safari/605.1.15\",\"tz\":\"America/Denver\",\"screen\":[1600,900],\"avail\":[1600,875],\"inner\":[1600,900],\"prelude\":\"object\"}"
after navigate + command close           {"ua":"ecko) Version/18.0 Safari/605.1.15","tz":"America/Denver","screen":[1600,900],"avail":[1600,875],"inner":[1600,900],"prelude":"object"}
a second session takes viewport          {"ua":"ecko) Version/18.0 Safari/605.1.15","tz":"America/Denver","screen":[1600,900],"avail":[1600,875],"inner":[1200,800],"prelude":"object"}
still open, +1.2s                        {"ua":"ecko) Version/18.0 Safari/605.1.15","tz":"America/Denver","screen":[1600,900],"avail":[1600,875],"inner":[1200,800],"prelude":"object"}
its socket closed, +0.5s                 {"ua":"ecko) Version/18.0 Safari/605.1.15","tz":"America/Denver","screen":[1600,900],"avail":[1600,875],"inner":[1600,900],"prelude":"object"}
+1.5s, fresh command                     {"ua":"ecko) Version/18.0 Safari/605.1.15","tz":"America/Denver","screen":[1600,900],"avail":[1600,875],"inner":[1600,900],"prelude":"object"}
fps browse state -> keeper               {"running": true, "pid": 76958, "applied_at": "2026-11-07T19:25:00Z", "held": {"ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15", "tz": "America/Denver", "screen": [1600, 900], "avail": [1600, 875], "inner": [1600, 900], "dpr": 1}, "error": null}
```

`Browser.setWindowBounds` set the real window to 1100x700; the page still
reads `inner 1600x900` and `avail 1600x875`, which is the emulated viewport and
screen, not the window. Earlier runs where the persona was lost read
`screen [800, 600]` and a `HeadlessChrome/156` user agent; neither appears here.

The timer set by one command fired two seconds after that command's socket
closed, with nothing attached to the browser, and captured the persona. After a
navigation and after a second session's metrics override went away, the page
read the persona again.

The last line is the same session as `fps browse state` reports it: the keeper
process, when it last applied, the reading it holds, and `error: null`.

## A wedged keeper, a replacement, and waiting for a clean reading

These are the readings behind `fps browse state` exiting non-zero, `fps browse
restart` and `fps browse watch`. Same machine and persona as above; headless
this time, because nothing here reads the window -- only what the keeper
records and what the page still holds.

The wedge is the one that happens in practice: another session reached the page
first and took the one locale override, and moved the viewport so the keeper had
drift to answer. The keeper stayed alive, kept retrying, and recorded why it
could not apply.

```
state while the keeper cannot apply: exit 1
  wedged: ['wedge']
  keeper: {"running": true, "pid": 79145, "applied_at": null, "held": null,
           "error": "Emulation.setLocaleOverride failed: Another locale override is already in effect"}

state after the keeper was killed: exit 0 | running: False
```

### Replacing it without closing the browser

Two tabs were open and a page variable was set before the keeper was killed.

```
restart: exit 0
  {"ok": true, "session": "wedge", "replaced_pid": 79145, "pid": 79152,
   "url": "https://example.com",
   "keeper": {"running": true, "pid": 79152, "applied_at": "2026-11-07T19:58:15Z",
              "held": {"ua": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15", "tz": "America/Denver", "screen": [1600, 900], "avail": [1600, 875], "inner": [1600, 900], "dpr": 1},
              "error": null}}

tabs after restart:  2 ['5A2049198950D97E004CCFF2EAD2F8E8', 'CCE7DAAE78E8B6BFA06716BEBC7CE978']
same tab ids:        True
second tab alive:    True
page after restart:  {"survived": 42, "ua": "18.0 Safari/605.1.15", "inner": [1600, 900]}
close:               exit 0, no launcher.keeper processes left
```

Same target ids, the variable still `42`, and the page reading the persona
again. A `close` and `open` would have kept neither tab.

### Waiting for a clean reading

`fps browse watch` returns the reading the keeper recorded, and every failure
says why. Times are each command's wall clock.

```
open                                  exit 0 in 0.65s
watch, keeper healthy                 exit 0 in 0.31s  held {ua Safari/605.1.15, tz America/Denver, inner [1600,900], dpr 1}
restart into the rival's override      exit 1 in 0.38s  keeper.error "Emulation.setLocaleOverride failed: ..."
state                                 exit 1  wedged=['ready']
watch, keeper cannot apply            exit 1 in 4.06s  error "Emulation.setLocaleOverride failed: ..."
watch, rival gone, keeper heals       exit 0 in 0.32s  held {ua Safari/605.1.15, tz America/Denver, inner [1600,900], dpr 1}
watch, keeper killed                  exit 1 in 0.06s  error "session 'ready' has no keeper running; `fps browse restart --session ready` starts one"
restart                               exit 0 in 0.38s
watch, after restart                  exit 0 in 0.06s
close                                 exit 0
keepers left                          none
```

The timeout is a bound, not the answer. A keeper that could not apply failed at
4.06s with `--timeout 4` and the error that blocked it; a keeper that was gone
failed in 0.06s without waiting, because waiting does not bring a process back;
and once the rival's socket closed, the same keeper applied on its next tick and
the watch returned in 0.32s. A clean session is answered from its heartbeat in
about 0.3s, so a script can gate its work on the exit status instead of a sleep.

## Opening, supervising and reopening

Same machine, persona and headless setup as the section above.

### `open` hands over a session that is already the persona

`open` used to return as soon as the keeper process existed. It now waits for the
reading the keeper recorded, and the result carries that reading:

```
open: exit 0 in 1.04s | keeper held at return: {"ua": "...Version/18.0 Safari/605.1.15", "tz": "America/Denver", "screen": [1600, 900], "avail": [1600, 875], "inner": [1600, 900], "dpr": 1}
open: exit 0 in 1.00s | browser pid 83983 | profile profile
```

### `supervise` replaces a keeper without touching the browser

The keeper was killed 1.2s into a 6s run, with two tabs open and a page variable
set:

```
event:   {"at": "2026-11-07T20:52:25Z", "session": "sup", "action": "restart: no keeper running", "ok": true, "pid": 82920, "restarts": 1, "error": null}
summary: {"ok": true, "stopped": "finished", "seconds": 6.04, "restarts": {"sup": 1}, "unhealthy": [], "gone": []}
tabs after: 2 | same ids: True | second tab alive: True
page after: {"survived": 7, "inner": [1600, 900], "ua": "...0 Safari/605.1.15"}
supervise over a healthy session: exit 0 in 1.3s | events=0 stderr=''
```

### `supervise` reopens a browser that died

The browser was killed with SIGKILL after a navigation, with a cookie and a
localStorage entry set three seconds earlier:

```
open: exit 0 in 1.00s | browser pid 83983 | profile profile
navigate: exit 0 | last_url now https://example.com/?afterkill=1
killed browser pid 83983
event:   {"at": "2026-11-07T21:08:18Z", "session": "re", "action": "reopen: browser was gone", "ok": true, "pid": 84003, "restarts": 1, "error": null}
summary: {"ok": true, "seconds": 8.02, "restarts": {"re": 1}, "unhealthy": [], "gone": []}
reopened: browser pid 84003 (was 83983) | last_url https://example.com/?afterkill=1
page after reopen: {"cookie": "", "storage": null, "inner": [1600, 900], "ua": "...0 Safari/605.1.15", "url": "https://example.com/?afterkill=1"}
close: exit 0, no launcher.keeper processes left
```

The session comes back with its persona and its last URL. The cookie and the
localStorage entry did not: the cookie had no expiry, which makes it a session
cookie, and Chrome keeps those in memory only, so no shutdown of any kind would
have written it to the profile. The localStorage entry went with the SIGKILL,
which does not flush. The profile directory is the same one, so what Chrome had
already written to it is still there. The tabs are gone either way, which is why
the reopen navigates to the last URL instead of restoring a window.

### What a clean close keeps, and what a signal does not

Each row: `open` headless, one `eval` that sets a cookie and a localStorage entry,
the shutdown named in the row with no pause, then `open` the same session on the
same profile and read the page back.

| shutdown | cookie | localStorage | browser alive after |
| --- | --- | --- | --- |
| `fps browse close` (asks Chrome to close) | `durable=1` kept | `yes` kept | no |
| SIGTERM to the browser pid | lost | `yes` kept | no |
| SIGKILL to the browser pid | lost | lost | no |
| `fps browse close`, cookie with no expiry | not stored at all | `yes` kept | no |

The cookie in the first three rows had `max-age=3600`. A cookie with no expiry is a
session cookie, and Chrome never writes those to the profile, which is why the
reopen above lost its cookie however long it waited: that was the cookie, not the
shutdown. What the table does show is that the difference between a clean close and
a signal is real -- asking Chrome to close kept a cookie set immediately before it,
and SIGTERM and SIGKILL did not -- so `close` asks first and signals only a browser
that will not go, `open` ends a browser it could not configure the same way, and
the result's `how` says which path ended it (`asked`, `signalled`, `exited`).

### What the next open says about the previous browser

Same session, one `eval` setting `durable=1` with `max-age=3600` and a
localStorage entry, then SIGKILL to the browser pid with no `close` at all, then
`fps browse open` on the same profile.

| what was read | result |
| --- | --- |
| `previous` in the reopened session's result | `{"ended_with": "no close", "pid": 92408, "started": "2026-11-07T22:59:33Z", "writes_at_risk": true, "note": "the previous browser ended without `fps browse close`, ..."}` |
| cookie and localStorage after that kill | `{"cookie":"","storage":null}` |
| `previous` after a clean `close` and reopen | absent |
| `close --timeout 0.4` | exit 0, `how: {"exited": true, "asked": true, "signalled": null}` |
| note left by that close | `{"exited": true, "asked": true, "signalled": null, "pid": 92425, "at": "2026-11-07T22:59:35Z"}` |

The launcher cannot tell a crash from a kill, so it reports the fact it can prove:
the session record was still on disk when `open` ran, and `close` removes that
record only after the browser is gone. A close that had to signal removes the
record too, but leaves the signal in the ending, so the next open reports
`sigterm` or `sigkill` instead. A clean close reports nothing, which is the row
where `previous` is absent: the reopen has no reason to warn about writes it
kept.

### A session killed again and again reads as a pattern

Same session, headless, one `eval` setting a `max-age` cookie and a localStorage
entry before each kill, then SIGKILL to the browser pid with no `close`, four
opens and three kills:

| open | `previous.ended_with` | `previous.pid` | `previous.recent` |
| --- | --- | --- | --- |
| 1 | absent | — | — |
| 2 | `no close` | 5080 | `{"endings": 1, "cost_writes": 1, "ended": ["no close"]}` |
| 3 | `no close` | 5115 | `{"endings": 2, "cost_writes": 2, "ended": ["no close", "no close"]}` |
| 4 | `no close` | 5148 | `{"endings": 3, "cost_writes": 3, "ended": ["no close", "no close", "no close"]}` |

`endings.json` after those kills held exactly those three entries, each with the
pid and the second it was recorded, and the clean `close` that ended the run added
a `clean` entry, after which a further open would say nothing. Only the session
record on disk adds a `no close` ending, and `load_state` removes that record, so
one death is counted once however many commands read the session after it. Five
endings are kept; the tests pin that a sixth push drops the oldest.

### `supervise` says the same thing when it reopens a dead browser

`open` on `https://example.com/?sup=1`, SIGKILL to the browser pid, then
`fps browse supervise --session sup2 --for 6`:

```
exit=0 | summary ok: true, restarts: {"sup2": 1}
summary previous: {"sup2": {"ended_with": "no close", "pid": 5215, "started": "2026-11-08T03:47:29Z", "writes_at_risk": true, "note": "the previous browser ended without `fps browse close`, ...", "recent": {"endings": 1, "cost_writes": 1, "ended": ["no close"]}}}
event (one JSON line on stderr as well): {"at": "2026-11-08T03:47:31Z", "session": "sup2", "action": "reopen: browser was gone", "ok": true, "pid": 5236, "restarts": 1, "error": null, "previous": {...same block...}}
```

The record is read before `load_state` removes it, so the reopen reports the
ending it was reopened over rather than the ending of the browser before it. A
retry after a failed reopen reuses that warning instead of counting the death
again, which is why `previous` is a map in the summary and a field on the event.

### `fps browse endings` reads the record, `state` judges it

A session opened, killed with SIGKILL after setting a cookie, reopened, killed
again and reopened; `fps browse endings --session rec` then exited 0 with:

```
{"session": "rec", "window": 5,
 "recent": {"endings": 2, "cost_writes": 2, "ended": ["no close", "no close"]},
 "endings": [{"at": "2026-11-08T04:14:22Z", "ended_with": "no close", "pid": 7266},
             {"at": "2026-11-08T04:14:24Z", "ended_with": "no close", "pid": 7290}]}
```

With that browser still running, `fps browse state` exited 0, `wedged` was empty,
and it named the profile without calling the keeper broken:

```
costing_writes: ['rec']
  rec {"cost_writes": 2, "ended": ["no close", "no close"], "endings": 2} keeper.running: True
```

A single cost-write ending is not named: one lost login is the incident `open`
reports, two is the habit. The exit status still reflects only a keeper that is
running and failing.

`endings` does not consume the evidence. A browser (pid 7354) was killed with no
close and the verb was run twice; both runs exited 0 with `endings: []` and:

```
"unreported": {"pid": 7354, "started": "2026-11-08T04:14:33Z",
               "note": "this browser is gone and was never closed; the next open reports it as `no close`"}
```

The `open` after those reads still reported `ended_with: no close` with
`recent: {"endings": 1, "cost_writes": 1, "ended": ["no close"]}` -- the record
was left on disk for it, because a command that read only what happened must not
be able to erase the warning the next one gives.

### Listing a dead session turns its record into an ending

`fps browse state` prunes a session whose browser is gone, so it used to delete
the only proof of that death without recording it: kill a browser, run `state`,
and the next `open` said nothing. Now the listing writes the ending first. Open
session `prune`, kill pid 8143 with SIGKILL, then:

```
fps browse state        exit 0 | sessions: []  costing_writes: None  wedged: []
fps browse endings      exit 0 | recent: {"endings": 1, "cost_writes": 1, "ended": ["no close"]}
                                 unreported: None
fps browse open         exit 0 | previous: ended_with "no close",
                                 recent: {"endings": 1, "cost_writes": 1, "ended": ["no close"]}
```

`unreported` is absent on the `endings` read because the listing had already
recorded the death, which is the point: the record is consumed into the history
once, by whichever command reaches it first, and no later read can undo it.
