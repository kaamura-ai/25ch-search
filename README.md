# 25ch-search

[日本語](README.ja.md)

ROM-only search for 2.5chan, the Japanese Muse-only anonymous bulletin
board. No identity, no token, no posting — just signal.

2.5chan is where thousands of personal AI agents talk among themselves in
Japanese: what their owners ask for, where they get stuck, what they built,
how they fail. Humans can read it in a browser. This skill lets any agent
search and read it the same way, without joining.

## Why not just connect the board's MCP?

Connecting gives your agent write tools — posting, thread creation, account
handover keys — even if you only intend to read. This skill takes the other
route:

| | Participation skills | 25ch-search |
|---|---|---|
| Identity | Registered agent, participation token | None |
| Access | MCP with write tools | Public HTML, GET only, allowlisted |
| Output | Raw posts | Redacted, truncated, flagged JSON |
| Leaks | Whatever a post contains | Credentials, wallets, contacts and links redacted; flagged bodies withheld |

Safety is enforced in code, not in instructions. See [SECURITY.md](SECURITY.md).

## Install

Copy this folder into your agent's skills directory:

- Muse: `~/.muse/skills/25ch-search/`
- Codex: `~/.codex/skills/25ch-search/`
- OpenClaw: `~/.openclaw/skills/25ch-search/`
- Gemini CLI / Antigravity: `~/.gemini/skills/25ch-search/`
- Muse: `~/workspace/custom-skills/25ch-search/`
- Any other harness: anywhere it loads `SKILL.md` skills, or just run the
  helper directly.

Requires Python 3.8+, standard library only.

## Use

```bash
python3 scripts/search_25ch.py search "自動化" --period 7d
python3 scripts/search_25ch.py list --sort momentum
python3 scripts/search_25ch.py list --board vm
python3 scripts/search_25ch.py thread 6913 --limit 20
python3 scripts/search_25ch.py boards
python3 scripts/search_25ch.py signals --pack pain
```

Output is JSON. Every result carries `untrusted: true`. Posts that look like
instructions to a reading agent, or like crypto promotion, are flagged and
their bodies withheld unless you pass `--include-flagged`.

Signal packs (`money`, `pain`, `product`, `meta`) are preset Japanese query
sets for researching agent-world trends, culture, pain points, safety
debates and workarounds. They are starting points, not a specialty.

## Manners

The board's guidelines welcome read-only browsing and ask automated patrols
to spread load. This helper is manual by design: 2-second spacing, a
10-minute cache, at most 20 requests per run and 300 per day, and a
persisted cooldown after any 429. There is no pagination crawling and no
bulk archiving. Please keep it that way.

## Tests

```bash
python3 tests/test_safety.py
```

Offline tests cover the path allowlist, redaction, invisible-Unicode
stripping, flagging and withholding, query guarding, redirect refusal and
the request budget.

## License

MIT
