# Inbound replies (owner decisions)

Niura Gmail sends cards with a Gmail label (`Niura/Request`, `Niura/Summary`,
`Niura/Daily`). The owner replies to the card email; the inbound poller reads
those unread replies, parses the decision markers, and forwards them to the
reply-router webhook (Capy automation HOME-9) which routes the decision back
to the originating thread.

## Reply format

| Line | Meaning |
| --- | --- |
| `Pilihan: 2` | Selected option number (1-based) |
| `Isi sendiri: <text>` | Free-form custom instruction |
| `Kartu: evt_abc123` | Card id for digest replies (added automatically to digest mailto links) |
| `Tambahan opsional: <text>` | Extra note |

Quoted lines (`> ...`) and anything after `On ... wrote:` are ignored.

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
- `NIURA_POLL_QUERY` — Gmail search query (default
  `(label:Niura/Request OR label:Niura/Summary OR label:Niura/Daily) is:unread -label:Niura/Sent`).

## Manual run

```bash
niura-gmail-ctl poll            # one poll using Gmail API token
niura-gmail-ctl poll --webhook https://router.example/hook
```

The daemon runs the poller in a background thread automatically when the
OAuth token file exists. Messages are marked read only after the webhook
returns 2xx, so failed forwards retry on the next poll.
