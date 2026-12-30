# Integration examples

Small, dependency-free recipes for talking to `niura-gmaild` (`127.0.0.1:8790`).

## Python — enqueue a card

```bash
python3 examples/send_card.py \
  --sender "Capy Agent · my-thread" \
  --kind request \
  --title "Pick the next step" \
  --body "### Report
- shipped the queue
- next: OAuth" \
  --option "Gmail API OAuth:primary transport via users.messages.send" \
  --option "Load test:simulate 1,000 events/day" \
  --recommendation "Option 1" \
  --dedupe-key turn-2026-12-30
```

## curl

```bash
curl -sS -X POST http://127.0.0.1:8790/v1/send \
  -H 'Content-Type: application/json' \
  -d '{
    "sender": "Capy Agent · my-thread",
    "kind": "summary",
    "title": "Turn report",
    "context": "### Done\n- queue\n- docs",
    "dedupe_key": "turn-42"
  }'

curl -sS http://127.0.0.1:8790/v1/status
curl -sS -X POST http://127.0.0.1:8790/v1/flush -H 'Content-Type: application/json' -d '{}'
curl -sS http://127.0.0.1:8790/metrics
```

## owner-mail.py drop-in

`bin/owner-mail-niura` accepts the same flags as `owner-mail.py` and enqueues
into Niura instead of sending directly:

```bash
bin/owner-mail-niura --sender "Capy Agent · my-thread" --kind request \
  --title "Pick the next step" --body-file report.md \
  --options-json options.json --recommendation "Option 1"
```

Safe switch for a whole machine (does **not** modify `owner-mail.py`):

```bash
python3 tools/switch_owner_mail.py status
python3 tools/switch_owner_mail.py enable   # installs ~/.capy/bin/owner-mail-niura + 0600 marker
python3 tools/switch_owner_mail.py disable  # rollback
```

## Webhook / automation

Any script that can POST JSON can drive the queue. For a daily report:

```bash
#!/usr/bin/env bash
set -euo pipefail
DAY="$(date -u +%F)"
curl -fsS -X POST http://127.0.0.1:8790/v1/send \
  -H 'Content-Type: application/json' \
  -d "{\"sender\":\"Capy Agent · daily\",\"kind\":\"report\",\"title\":\"Daily report $DAY\",\"context\":\"$(cat report.md | sed ':a;N;$!ba;s/"/\\"/g')\",\"dedupe_key\":\"daily-$DAY\"}"
```

## Inbound replies

If you configure `NIURA_ROUTER_WEBHOOK`, the poller forwards parsed owner
replies to it:

```json
{"source":"niura-gmail","type":"reply","pilihan":2,"isi_sendiri":null,"kartu":"evt_abc","tambahan":"fast","subject":"Re: ...","body":"Pilihan: 2"}
```

See [../docs/INBOUND.md](../docs/INBOUND.md).
