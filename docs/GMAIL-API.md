# Gmail API transport (OAuth)

Phase 2's primary transport sends through the Gmail account the owner already
uses — no third-party relay.

## Requirements

1. An OAuth refresh-token file at `~/.capy/gmail-oauth-token.json` (0600) by
   default, or `~/.capy/niura/token.json` when `NIURA_OAUTH_TOKEN` is set (the
   systemd unit in `ops/systemd/niura-gmaild.service` sets it so all
   credentials live in `~/.capy/niura/`). Produced by the owner consent helper
   `tools/oauth_consent.py` (see `docs/oauth-setup.md`; the older
   `~/.capy/bin/gmail_oauth.py` writes the same shape). Format:

   ```json
   {"client_id": "...", "client_secret": "...", "refresh_token": "..."}
   ```

   Override the path with `NIURA_OAUTH_TOKEN`.
2. Scopes already requested by the consent script:
   `gmail.send` and `gmail.modify`.

## Behaviour

- Access tokens are refreshed via `https://oauth2.googleapis.com/token` and
  cached **in memory only** (never written to disk, logs, or audit).
- `users.messages.send` posts a multipart/alternative RFC 2822 message
  (`From: <sender> <owner@gmail.com>`, `Subject`, `text/plain`, `text/html`).
- After sending, the message gets a native Gmail label via
  `users.messages.modify`: `Niura/Request`, `Niura/Summary`, or `Niura/Daily`
  (created on first use).
- `threadId` can be passed for native threading; digests use their own thread.
- Incremental inbound sync: `users.history.list?startHistoryId=…&historyTypes=messageAdded` (2 quota units per page) returns newly added message ids; the poller stores the latest `historyId` in SQLite `meta` and falls back to `messages.list` (5 units) on first run or expired history (404).
- Deterministic threading headers: when a send resolves an existing Gmail thread, the MIME includes `In-Reply-To` (previous deterministic `Message-ID`) and `References` (chain of prior ids). Each outbound ref stores `rfc_message_id` and `references_header` in SQLite; ids are SHA-256 derived from the message inputs + timestamp, and header values are sanitized to `<...>` tokens only.
- Errors map to the shared taxonomy: quota text → `QuotaExceededError`
  (defer to reset), 5xx/429/network → retryable, other 4xx → permanent.
- With `NIURA_TRANSPORT=auto`, a valid token file makes Gmail API the active
  transport; otherwise Niura falls back to the Apps Script web app.

## Switching

```bash
# temporarily force a transport
NIURA_TRANSPORT=gmail_api niura-gmail-ctl doctor --json
```

`GET /v1/status` reports `transport: "gmail_api"` when active.

## Native Gmail filters (optional, operator-managed)

Niura requests only `gmail.modify` + `gmail.send` and does not call the Gmail
filters API. If you want server-side routing in addition to Niura's labels
(`Niura/Request`, `Niura/Summary`, `Niura/Daily`), you can enable the extra
`gmail.settings.basic` scope and manage filters yourself (Gmail UI or
`users.settings.filters.create` / `.list`). Typical filters:

- Label incoming owner replies `Niura/Request` so a custom narrow
  `NIURA_POLL_QUERY='label:Niura/Request is:unread'` is enough.
- Skip the inbox for your own card senders (`from:me subject:"[Capy Agent"`) to
  keep the owner inbox focused on decisions; Niura already skips own cards
  during polling.

Example REST payload (requires `gmail.settings.basic`):

```json
{"criteria": {"from": "me", "subject": "[Capy Agent"}, "action": {"addLabelIds": ["Label_2"], "removeLabelIds": ["INBOX"]}}
```

Native filters are optional: the default poller (`is:unread`) plus metadata-first
candidate filtering already works without extra scopes.
