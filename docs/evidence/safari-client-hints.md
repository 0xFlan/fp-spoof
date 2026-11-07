# A Safari persona at browserleaks/client-hints

Read on 2026-11-07 from `https://browserleaks.com/client-hints`, through a stored
`safari-mac-0000` persona. The page reports what its own server received, so these
are request headers on the wire, not values a script reported.

## Before: identity hints removed, the rest still sent

The extension's rule removed the eleven `sec-ch-ua*` headers and the launcher
withheld `userAgentMetadata`, and the page still listed:

```
API Support              False    brands undefined    platform undefined
Sec-CH-UA                not received
Sec-CH-UA-Platform       not received
Sec-CH-UA-Mobile         not received
Sec-CH-UA-Full-Version   not received
Sec-CH-UA-Platform-Version  not received
Sec-CH-Arch              not received
Sec-CH-UA-Bitness        not received
Sec-CH-UA-Model          not received
Sec-CH-UA-Form-Factors   not received

Sec-CH-Viewport-Width    1600     Viewport-Width   1600
Sec-CH-Viewport-Height   900
Sec-CH-DPR               2        DPR              2
Sec-CH-Device-Memory     16       Device-Memory    16
RTT                      50       Downlink         1.45      ECT  4g
Sec-CH-Prefers-Color-Scheme        dark
Sec-CH-Prefers-Reduced-Motion      no-preference
Sec-CH-Prefers-Reduced-Transparency no-preference
```

Chrome sends the `prefers-*` hints by default and the rest once a page opts in
with `Accept-CH`. The local verification server never opted in, which is why the
run was green while a detector site could read Chromium under a Safari user agent.

## What cannot suppress them

Measured on the same page, same persona:

| Attempt | Result |
| --- | --- |
| `--disable-features=` every `ClientHints*`, `PrefersColorSchemeClientHintHeader`, `NetworkQualityEstimator` | identical header set |
| `--disable-blink-features=` the same names | identical header set |
| `Emulation.setClientHintsOverride` with an empty list | `'Emulation.setClientHintsOverride' wasn't found` |
| `Emulation.setUserAgentOverride` without `userAgentMetadata` | removes the identity trio only (kept) |

Chrome's declarative rules can remove any named header, so the removal lives in
`extension/src/hints.js`, and the launcher's verification page now opts in with
`Accept-CH` so the assertion covers them.

## After

`fps verify --name safari-mac-0000 --extension`:

```
sec-ch-ua header        absent    absent    ok
navigator.userAgentData absent    absent    ok
client hint headers     absent    absent    ok
29/29 checks passed
5/5 plausibility rules held
```

`fps verify --browser safari --platform mac` (launcher only, no extension) still
reports `client hint headers  absent  device-memory, downlink, dpr, ect, rtt, ...`
for the reason above: no CDP command removes a request header.

## Firefox

No Firefox persona exists and none is generated: the catalog covers
`chrome`, `edge` and `safari`. Telling Chrome to claim a Firefox user agent
would produce an identity that contradicts itself on traits no override reaches
(`navigator.oscpu`, the absence of `chrome.*`, Gecko-only CSS and layout
behaviour), so the rule for a Firefox persona stays covered by
`sends_client_hints()` and the header list, not by a live run.
