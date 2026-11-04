# Automated browsing with `fps agent`

`fps agent` is a small, dependency-free HTTP client for scripts and agents
that need to read pages on the web. It exists because most automated traffic is
refused for reasons that have nothing to do with fingerprinting: it hammers a
host, ignores `robots.txt`, retries a `429` immediately, and arrives with a
browser user agent that claims to be a person.

## What it does

| Behaviour | Detail |
| --- | --- |
| Honest identity | Sends `Facet-Agent/0.4 (+repository URL)`. `--user-agent` lets you add your own contact address. |
| `robots.txt` | Fetched once per origin, cached for an hour, and obeyed before each request, including `Allow`/`Disallow` longest-match and `Crawl-delay`. |
| Spacing | One request per host per `--delay` seconds, or the site's `Crawl-delay` if that is longer. |
| Retry | `429`, `502`, `503`, `504` are retried up to three times, waiting the site's `Retry-After` when it sends one, otherwise an exponential backoff with jitter. A refusal (`401`, `403`, `407`) is never retried. |
| Revalidation | `ETag` and `Last-Modified` are stored, so a repeat visit sends a conditional request and accepts `304` instead of downloading the page again. |
| Block detection | A challenge page (`CAPTCHA`, "checking your browser", "verify you are human", …) is reported as `blocked` and the client stops. |
| Cache | Bodies and validators live in `$FPSPOOF_HOME/agent-cache` (`0600` files inside a `0700` directory). `--no-cache` keeps everything in memory. |

## What it refuses to do

`fps agent` is not an anti-bot bypass and does not pretend to be a person:

- it does not rotate personas, user agents, or fingerprints per request;
- it does not solve or outsource CAPTCHAs;
- it does not retry a `403`, rotate an IP, or replay a challenge token;
- it does not ignore `robots.txt` unless you pass `--ignore-robots`, which is
  only appropriate for a site you own.

If a site refuses automated access, that is its decision. The honest options
are its API, a data export, a licence, or asking the owner.

## Usage

```bash
fps agent https://example.com/page
fps agent --delay 2 --json https://example.com/a https://example.com/b
fps agent --out ./pages https://example.com/page
fps agent --ignore-robots http://localhost:8000/   # your own server
```

Each URL prints one line:

```
200   12.4 KB  fresh   https://example.com/page
304    0.0 KB  cached  https://example.com/page
```

The JSON form returns, per URL: `status`, `ok`, `blocked`, `reason`, `bytes`,
`content_type`, `from_cache`, `revalidated`, `attempts`, `waited`, `notes`, and
`text`.

Exit status is `0` when every URL was fetched (from the network or a validated
cache), `1` when any URL was refused or blocked, and `2` for a URL that is not
`http(s)`.

## Why this is the useful part

A site that is willing to serve an automated client will usually do so when the
client behaves predictably: it identifies itself, respects `robots.txt`, spaces
its requests, honours `Retry-After`, and asks for only what changed. Those are
the failures that turn an allowed client into a rate-limited one. Nothing in
this module changes what the site believes about the device; for that, use a
persona with the extension or the launcher, and only on sites where you are
welcome.
