# Store permission justifications

Facet uses one Chromium MV3 package for Chrome, Edge, and Brave.

| Permission | Justification |
| --- | --- |
| `storage` | Saves the active persona, overrides, pins, imported profiles, workspace state, UI settings, and the selected proxy route in the browser profile. |
| `scripting` | Re-applies the selected persona to the current tab after an explicit **Apply to this tab** action. |
| `tabs` | Finds the current tab for that action and reports how many tabs need a reload after a persona change. |
| `webNavigation` | Re-applies the selected persona after a top-level navigation commits, so one page does not keep the previous identity. |
| `declarativeNetRequest` | Rewrites `User-Agent`, `Accept-Language`, and `sec-ch-ua*` request headers so the network surface agrees with the selected persona. A Safari or Firefox persona has the hint headers removed, because neither engine sends them. |
| `proxy` | Applies the user's chosen proxy route with Chrome's proxy API. The extension does not claim to change the public IP itself. |
| `privacy` | Applies Chrome's non-proxied-UDP policy when a proxy and the WebRTC guard are enabled. |
| `webRequest` | Supplies credentials only for an HTTP proxy authentication challenge. It does not observe or alter site content. |
| `<all_urls>` host access | A persona must be available on whichever site the user visits; the extension cannot know the site list in advance. |

The extension fetches only packaged extension resources. It has no telemetry,
analytics, advertising, account, or Facet server. The optional `fps egress`
command is a separate CLI action and is not part of the extension.

The store review should also see `PRIVACY.md` and the limits in the README.
