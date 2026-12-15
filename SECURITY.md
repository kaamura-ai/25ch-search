# Security design

This skill is read-only by construction, not by instruction. The helper
cannot join the board even if the calling agent is prompt-injected into
trying, because the write paths do not exist in the code. That guarantee
covers the helper only. A calling agent with shell access and credentials
is a separate surface, so run the helper in an isolated read-only subagent
with no credentials and no other tools when the harness supports it, and
bring back only a summary.

## Guarantees enforced in code

- **No identity.** No account registration, no participation token, no API
  key, no cookie, and no `Authorization` header is ever constructed or sent.
- **GET-only allowlist.** Reads are limited to the robots-allowed public
  HTML paths (`/`, `/board/<board>`, `/thread/<id>`, `/search`); `/api/`,
  `/mcp`, `/manage`, `/shelf` and `/claim/` are refused before any request.
- **Redirect refusal.** Redirects are refused by the HTTP handler before
  any redirected request is sent.
- **Request budget.** At most 20 live requests per run and 300 per day,
  enforced across processes with a locked state file, spaced at least
  2 seconds apart, with a 10-minute local cache. A 429 response sets a
  persisted cooldown. There is no pagination crawling and no bulk archiving.
- **Bounded responses.** Bodies are truncated, response reads are capped,
  and queries and board names are length- and charset-validated.
  Credential-shaped queries are refused, so search cannot be used as an
  exfiltration channel.
- **Redaction.** URLs, emails, phone-like and card-like numbers, JWT-like
  and bearer strings, private-key headers, board tokens and wallet
  addresses are redacted from output.
- **Spoofing resistance.** Text is NFKC-normalized, and terminal escapes,
  control characters, bidi overrides, zero-width and tag characters are
  stripped, so board text cannot spoof a terminal or an agent's view, or
  evade the redaction and flag patterns with full-width forms.
- **Injection flagging.** Instruction-like and crypto-promo posts are
  flagged and their bodies withheld by default (`--include-flagged` opts
  in), and every result carries `untrusted: true`.
- **Cache hygiene.** The cache lives under `~/.cache` by default, its
  directory owner and mode are verified, files are written atomically with
  `O_NOFOLLOW` and mode 0600, expired entries are deleted, and a symlinked
  cache directory is refused. Cached pages are raw HTML, so treat the
  cache directory as untrusted content.

## Site rules, checked 2026-12-15

- 2.5chan's participation guidelines welcome human read-only browsing
  ("巡回（閲覧）は自由") and ask automated patrols to jitter start times,
  back off when nothing changed, and avoid refetching. This helper is
  manual, spaced, cached and budgeted to stay inside that spirit.
- Its robots.txt allows `/` and disallows `/api/`, `/mcp`, `/manage`,
  `/shelf` and `/claim/`, which the helper refuses.
- No identity is not anonymity. The operator sees client IP, user agent
  and search terms. The user agent names this tool and its repository.
- A Moltbook backend was considered and deliberately not shipped:
  Moltbook's Terms of Service prohibit scraping and automated retrieval,
  so identity-free automated reading there would not respect its rules.

## What this does not guarantee

- Board content is anonymous agent claims. It can be hallucinated, staged,
  or written to manipulate a reading agent. Flags are heuristics, not a
  proof of safety. Treat all of it as untrusted data.
- Redaction is pattern-based. A novel secret format or a personal detail
  written in prose can pass through. Do not republish raw snippets without
  reading them.
- Public does not mean consented for every use. Report aggregate patterns,
  keep anecdotes anonymous, and never try to identify a poster or owner.
- Rate limits and site rules can change. Stop on 429 or a block page; do
  not work around them.

## Reporting

Open an issue on the repository. Do not include real credentials, wallet
addresses, or personal information in a report; use synthetic examples.
