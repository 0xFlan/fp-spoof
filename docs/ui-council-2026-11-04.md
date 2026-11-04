# UI Council: guided tuning in the popup

**Date:** 2026-11-04

**Status:** binding for the Facet 0.4.x popup. This document supersedes the
popup control map in [`ui-council.md`](ui-council.md) where the two differ; the
earlier Active-Slot Ledger decision (one active persona, popup plus full-tab
editor, explicit active slot) still stands.

**Product:** Facet. The repository and Python distribution remain `fp-spoof`;
the command remains `fps`.

**Terms used in this decision:**

- **Janus** is the two-surface invariant: the JavaScript values and the request
  headers resolve from the same persona.
- **Hecate** is the three-way invariant: JavaScript, headers, and the proxy /
  WebRTC policy resolve from that same persona.

## Why this council was called

The shipped popup had grown a picker, reroll/new actions, pins, a location and
network panel, four one-axis shuffle buttons, an apply button, and an advanced
link. The full-tab editor exposed every generated field, including raw screen
dimensions, CPU, GPU, locale, coordinates, and seeds.

That created a real product question rather than a cosmetic one. A first-time
user needs a small, fast surface. An anti-fingerprinting reviewer knows that
"edit each field independently" is how coherent personas become detectable.
A support lead knows that a user who cannot see what changed cannot tell whether
the product works. The council was asked to decide the popup's job, not to add
more settings.

The three reviewers were deliberately selected for different first duties.
They were allowed to disagree, and they did.

## 1. The three positions

### Iris Vale — design and restraint

**First duty:** the popup should feel like a decision, not a control panel.

Iris opened by rejecting the premise that a popup is a settings editor. A popup
is a small, temporary surface that is destroyed whenever focus moves. Every
control there competes with the one thing the user opened it for: choosing
which browser identity to present and applying it.

Her proposal was two levels of intent:

1. **Choose a persona.** One picker, one reroll, one new identity. The active
   persona is a complete, generated object.
2. **Tune a small number of coherent bundles.** A city is not a timezone field
   and a coordinate field; it is one place. A screen is width, height, and pixel
   ratio together. CPU and memory are one hardware story. A GPU renderer and
   its vendor are one graphics story. Noise is a stable seed pair, not a
   per-read dice roll.

She wanted these bundles collapsed behind one **Tune device** disclosure. The
popup's primary action remains **Apply to this tab**. Nothing should look like a
promise to change the network.

**Iris rejects:** a popup with a field for every value in the persona, a
permanent grid of sliders, raw user-agent editing, an IP-address input, and a
"randomize everything" button that changes an identity the user just chose.

**Iris's challenge to the other two:** "If you put every field in the popup,
you have not built a popup. You have built the advanced editor with less room."

### Noor Haddad — anti-fingerprinting and opsec

**First duty:** do not let the UI help the user build a fingerprint that no real
device would produce.

Noor accepted the Active-Slot Ledger, but not the idea that every generated
field should be independently editable from the quick surface. A person who
sets a macOS user agent, a Windows GPU, an iPhone touch count, and a 4K screen
with 1x DPR has not created four useful choices; they have created a profile
that is easier to separate from real traffic than the unmodified browser.

Noor's rule was stricter than "show a warning":

- **Fatal incoherence must block the write.** No "save anyway" in the quick
  path. If the selected values cannot describe a real device, the popup must
  show the error and leave the previous persona in place.
- **Warnings may be saved only with a visible warning.** A language/timezone
  mismatch, for example, is a real-world possibility and not a hard
  impossibility. It must remain visible after the save, not disappear into a
  tooltip.
- **Permitted quick controls must be constrained to values that already exist
  in generated, platform-matched personas.** A screen pick comes from the same
  OS family, not from arbitrary width/height/DPR inputs.
- **Identity fields are not quick controls.** The user agent, client hints,
  platform key, and touch points stay read-only in the editor and never appear
  in the popup.
- **Stable noise is mandatory.** Canvas and audio noise must be seeded by the
  persona and remain stable across repeated reads, reloads, and browser
  restarts. "Randomize noise" means rotate a stored seed, not randomize each
  call.

Noor's position on the network was blunt: a JavaScript extension cannot change
the public IP address. A proxy or an OS/VPN route changes where traffic leaves;
it does not make the extension an IP spoofer. TLS/JA3/JA4 is below the extension
boundary and is not changed by the extension or a plain launcher. The UI must
name those limits instead of implying a capability.

**Noor rejects:** free-form editing in the popup, a fake IP field, an
"anonymous" or "undetectable" badge, auto-fixing a warning without telling the
user, per-read noise, editable UA/client hints, and any TLS toggle presented as
a browser-level guarantee.

**Noor's challenge:** "A warning that the user can dismiss while the incoherent
value is already written is not validation. It is decoration."

### Gabe Okafor — growth and support

**First duty:** a new user must be able to answer "did my browser actually
change?" without opening a terminal first.

Gabe agreed with Iris about visual restraint, but not with making the popup so
minimal that a user cannot see the product working. Support tickets rarely say
"my persona failed validation." They say "I picked something and nothing
happened." The popup needs a visible "Now reporting" summary, a clear route
statement, and a named next step when the user wants proof.

Gabe's proposal:

- Keep **Reroll** and **New** as one-click whole-persona actions. Do not ask a
  new user to assemble a device from fields.
- Keep a compact **Now reporting** list: user agent, screen, cores/memory,
  locale, GPU, device.
- Put a **Copy `fps verify` command** in the popup. A button cannot run a
  terminal command or claim the browser passed, but it can hand the user the
  exact command for the active persona.
- Use plain labels and short explanations. "Tune device" is clearer than
  "override subset"; "Not applied" is clearer than "coherence invariant
  violation."
- Do not make the user open Advanced to find the verification path.

Gabe was willing to accept warnings, but insisted that the warning and the
affected field be visible in the same surface as the action that caused it.

**Gabe rejects:** hiding verification behind documentation, a silent save, a
popup that only says "persona active" without showing any values, and raw
CLI/error text as the primary explanation.

**Gabe's challenge:** "Restraint is good until the user cannot tell whether the
extension did anything. Then it is just a quiet failure."

## 2. The disagreement, forced into the open

| Question | Iris | Noor | Gabe | What happened |
| --- | --- | --- | --- | --- |
| Should the popup expose per-field controls? | No; bundles only | No; only platform-matched generated values | Users need something to tune, but not everything | Iris and Noor won the principle. The popup gets **bundles**, not raw fields. |
| Should the full-tab editor lose its field-by-field editing? | Keep a deliberate advanced surface | Remove it; it produces incoherent profiles | Keep it for support and power users, but do not lead with it | Noor lost the removal argument. Advanced remains, but it is not the quick path and saves are error-gated. |
| How much should be visible by default? | One picker and one primary action | Only the active persona and validation state | Show the reported values and a verify hand-off | The popup keeps a compact **Now reporting** summary and a collapsed **Tune device** panel. |
| Randomize whole personas or fields? | Whole persona | No per-read randomness; stable personas | One-click reroll is the growth feature | Whole-persona reroll/new stays. Group tuning is explicit. Seeds remain stable. |
| Is IP a control? | No | No; it would be a lie | Show the real route so users are not confused | No IP input. The existing route/IP note states the truth. |
| How do we prove it worked? | Do not turn the popup into a test report | No fake "passed" badge | Give the user the command | The popup offers a **Copy `fps verify` command** action and never claims the command ran. |
| What about warnings? | Keep them quiet | Block errors; surface warnings persistently | Show them where the user acted | Errors block the write; warnings are saved with the warning visible in the verdict and status. |

The sharpest conflict was Noor versus Iris over the advanced editor. Noor
argued that if field-by-field editing is unsafe in the popup, it is unsafe
everywhere. Iris argued that "unsafe as a first-run control" is not the same as
"unavailable to an expert": the editor has room for labels, a coherence card,
and a disabled save button. Gabe sided with Iris because support needs a place
to inspect a user's exact persona.

The resolution is not a compromise that pretends the risk away. It is a
**separation of surfaces with a hard gate**:

- The popup may only produce changes that stay inside a generated,
  platform-matched bundle.
- The advanced editor may edit individual fields, but it exposes the coherence
  result next to the save button and refuses to save on a fatal error.
- Neither surface exposes identity fields as free-form quick edits.
- Neither surface offers an IP-address control.

## 3. Binding decision

### 3.1 The popup is a picker, a guided tuner, and a hand-off

The popup keeps:

- the active persona picker;
- **Reroll** (honoring pins) and **New** (next whole persona);
- the pin chips;
- the Janus/Hecate verdict and **Now reporting** summary;
- the location and network bundle (**Location & network**);
- the four one-axis shuffle shortcuts;
- **Apply to this tab** and **Advanced**.

It adds one collapsed **Tune device** panel with exactly these bundles:

| Bundle | Values changed together | Source constraint |
| --- | --- | --- |
| Screen & pixel ratio | `screenX`, `screenY`, `pixelRatio` | Generated persona from the same platform |
| CPU & memory | `hardwareConcurrency`, `deviceMemory` | Generated persona from the same platform |
| GPU renderer | `webglRenderer`, `webglVendor` | Generated persona from the same platform |
| Noise | `canvasSeed`, `audioSeed` | Existing stable seed rotation |

There are no free-form number inputs in this panel. There is no user-agent,
client-hint, platform, touch-point, timezone, coordinate, language, TLS, or IP
field in the panel. The city picker remains the one place where timezone and
coordinates move together. Language/locale editing stays in the full-tab
editor, where it is checked against the timezone. The route picker remains a
route picker, not an IP spoofer.

The panel also contains **Copy `fps verify` command**, which copies:

```text
fps verify --extension --name <active persona>
```

Copying is a hand-off, not a test result. The popup must not say "verified" when
it has only copied a command.

### 3.2 Randomization and stability

- A generated persona is a complete, stable object.
- **Reroll** cycles to another whole persona while honoring pins.
- **New** selects the next whole persona.
- The four shuffle shortcuts replace only their named group from another
  generated persona.
- **Rotate noise** changes the stored seeds; it does not make canvas or audio
  random per call.
- Canvas/audio output must remain identical for the same persona and seed on
  repeat reads, reloads, and browser restart.
- There is no "randomize everything on every page" mode.

### 3.3 Coherence validation

The quick path validates before writing:

1. Build the candidate from the current resolved persona plus the chosen
   bundle.
2. Run the shared `check()` with the location table.
3. If any problem is an **error**, do not persist, do not apply, and show the
   field and message in the verdict/status. The prior persona remains active.
4. If the result has only **warnings**, persist it, apply it, and keep the
   warning visible in the verdict and status. Do not silently normalize the
   user's choice.
5. The advanced editor uses the same rule and disables **Save** on a fatal
   error.

A deliberately incoherent value (for example, a desktop DPR above 2) must be
visibly rejected. A warning is not a rejection: it is a saved, visible caveat.

### 3.4 IP, proxy, WebRTC, and TLS

- **No IP field.** The extension cannot change the public IP address. Only a
  proxy or the OS/VPN route changes where traffic leaves.
- The route control selects **System / VPN**, **Direct**, or **Proxy server**.
  The route note names the actual route and explicitly states the remaining
  limit.
- The WebRTC leak guard is a browser policy, not anonymity. It filters local
  candidates when enabled and blocks non-proxied UDP only when a proxy is
  configured. STUN can still reveal a public address.
- **TLS/JA3/JA4, HTTP/2, TCP, fonts, and native GPU behavior are not spoofed by
  the extension.** A plain launcher leaves TLS alone. Any local TLS bridge is a
  separate, optional launcher feature, not a popup control.
- The popup may say "headers are live" after a write. It may not say
  "anonymous", "undetectable", or "IP changed".

### 3.5 Popup versus `fps` CLI

- The popup is for choosing, inspecting, bundle-tuning, applying, and copying
  the verification command.
- The full-tab editor is for deliberate field-by-field work, with the coherence
  gate and read-only identity fields.
- The CLI owns generation, launch, route verification, and the final
  observed-versus-expected report. The GUI cannot run `fps verify` itself.
- The verify command names the active persona, so copying it is reproducible.

## 4. Rejected alternatives

| Alternative | Why it was rejected |
| --- | --- |
| Put every generated field in the popup | It turns a 360 px popup into a settings maze and duplicates Advanced. Iris's restraint argument won. |
| Remove the advanced editor entirely | It would remove the only surface for inspecting and deliberately fixing a persona; support and power users lose the exact-field view. Noor's concern is handled by the error gate, not by deleting the editor. |
| Allow arbitrary screen/CPU/GPU values in the popup | Arbitrary combinations are exactly how personas become incoherent. Quick values come from generated, same-platform personas. |
| Add an IP-address field or "spoof IP" switch | It would be false. JavaScript cannot change the public IP; only the route can. |
| Add a TLS/JA3 toggle to the popup | The extension is below that boundary; a popup toggle would imply a guarantee it cannot make. |
| Randomize noise on every read | It breaks reproducibility and is easier to detect. Seeds remain stable until the user rotates them. |
| Auto-fix warnings before saving | It hides the user's choice and the caveat. Warnings are saved visibly. |
| Save fatal errors with a confirmation dialog | A quick-surface "yes, save the impossible profile" path defeats validation. Errors block the write. |
| Show a green "verified" badge after applying | Applying a tab patch is not verification. The popup copies the command instead. |
| Make the popup the only surface | The full-tab editor is needed for deliberate field work and support; the popup is the quick path. |

## 5. What the implementation must prove

- The panel's bundles are declared once in `extension/src/schema.js`
  (`TUNE_BUNDLES` and `NOISE_BUNDLE`): each bundle names its fields, its option
  value and label, and the popup builds its rows from that table. No bundle
  exists only in the DOM.
- The popup exposes the four bundles and no IP/TLS/raw-identity fields.
- The shipped mirror and `fps gen --all` provide at least two whole-persona
  screen/DPR variants per desktop platform, all validated by the same checker;
  the verification harness must use those shipped personas rather than inject
  a temporary workspace preset.
- Changing a bundle writes `state.overrides` through the worker, changes the
  resolved persona, and changes observed `navigator` / `screen` / WebGL /
  canvas / Intl values in a real Chromium run.
- A deliberately incoherent advanced edit disables **Save** and shows the
  error; the popup rejects a fatal candidate before writing.
- The copied command contains `fps verify --extension --name <active>`.
- Canvas/audio hashes stay stable for the same persona and seed across repeat
  reads, reload, and browser restart.
- The store package check still passes with the new popup.
- The public store documentation separates public submission material from
  private publisher operations without committing secrets.

This is the decision the code implements.
