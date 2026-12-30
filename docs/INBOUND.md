# Inbound replies (owner decisions)

Niura Gmail sends cards with a Gmail label (`Niura/Request`, `Niura/Summary`,
`Niura/Daily`). The owner replies to the card email; the inbound poller reads
unread replies (including replies to cards sent outside the daemon, e.g. by
`owner-mail.py`, which carry no `Niura/*` label), parses the decision markers,
and forwards them to the reply-router webhook (Capy automation HOME-9) which
routes the decision back to the originating thread.

## Reply format

| Line | Meaning |
| --- | --- |
| `Pilihan: 2` | Selected option number (1-based) |
| `Isi sendiri: <text>` | Free-form custom instruction |
| `Kartu: evt_abc123` | Card id for digest replies (added automatically to digest mailto links) |
| `Tambahan opsional: <text>` | Extra note |

Quoted lines (`> ...`) and anything after `On ... wrote:` are ignored.

Markers must be on a single line (`Pilihan: 2`, not the card heading `Pilihan:`
followed by a numbered list). Card templates themselves are therefore never
mistaken for owner replies, and unread messages without a marker are counted as
`skipped` without being marked read.

## Forwarded payload

```json
{
  "source": "niura-gmail",
  "type": "reply",
  "sender": "owner@gmail.com",
  "subject": "Re: [Capy Agent · thread] request — Title",
  "body": "Pilihan: 2\nTambahan opsional: cepat",
  "pilihan": 2,
  "isi_sendiri": null,
  "kartu": "evt_abc123",
  "tambahan": "cepat",
  "message_id": "18f...",
  "thread_id": "18e...",
  "received_at": "2026-12-30T01:00:00Z"
}
```

## Configuration

- `NIURA_ROUTER_WEBHOOK` — URL of the router webhook. If empty, parsed
  replies are reported but not forwarded and the mail stays unread.
- `NIURA_POLL_SECONDS` — daemon poll interval (default 60).
- `NIURA_POLL_METADATA_FIRST` — fetch `format=metadata` (20 quota units) first and only fetch full content (60 units) for candidate replies: subject starts `Re:`/`Fwd:` or sender differs from the owner profile address. Own cards are skipped after metadata, cutting poll cost roughly 3x on card-heavy inboxes (default `true`; set `false` to fetch full content for every unread message).
- `NIURA_POLL_HISTORY_SYNC` — after the first poll, use Gmail `users.history.list` (`historyTypes=messageAdded`, 2 quota units per page) from the stored `historyId` (`meta.inbound_history_id` in SQLite) instead of re-listing all unread messages; only newly added messages are fetched (then metadata-first/full candidate rules apply). Expired history ids (404) fall back to the list query and refresh the stored id. Default `true`; set `false` to always list unread messages.
- `NIURA_POLL_QUERY` — Gmail search query (default `is:unread -label:Niura/Sent`).
  Every unread message is inspected, but only messages with a valid single-line
  decision marker are forwarded; own cards without a marker are skipped. To limit
  polling to labelled cards, set e.g.
  `NIURA_POLL_QUERY='(label:Niura/Request OR label:Niura/Summary) is:unread'`.

## Manual run

```bash
niura-gmail-ctl poll            # one poll using Gmail API token
niura-gmail-ctl poll --webhook https://router.example/hook
```

The daemon runs the poller in a background thread automatically when the
OAuth token file exists. Messages are marked read only after the webhook
returns 2xx, so failed forwards retry on the next poll.

Each forwarded reply resolves `event_id` from `outbound_refs` (by `Kartu:`,
message id, or Gmail thread id) and writes a metadata-only audit entry
(`action=inbound`, `status=forwarded|error`, `http_status`, `event_id`; never
sender, subject, body, or custom text). The latest poll summary is exposed at
`GET /v1/status` under `inbound.last_poll` (`checked`, `parsed`, `forwarded`,
`skipped`, `errors`, `metadata_fetches`, `full_fetches`, `source`
(`list`/`history`), `last_item` with message/event id and webhook status).
`niura-gmail-ctl poll` wires the same resolver and audit log.
