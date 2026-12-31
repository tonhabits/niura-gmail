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

## Python — reusable client for agent frameworks

`examples/client.py` is a dependency-free client class (`NiuraClient`) plus CLI for status, uptime, flush, send, and wait:

```bash
python3 examples/client.py status
python3 examples/client.py send --kind request --title "Pick the next step" \
  --body "### Report
- shipped v1.15" \
  --option "Option A:do A" --option "Option B:do B" --recommendation "Option A"
python3 examples/client.py wait --timeout 60
```

From an agent framework, wrap the two calls as tools (function-calling schema):

```json
[
  {"name": "niura_send_card",
   "description": "Send an owner decision card through Niura Gmail and return the event id.",
   "parameters": {"type": "object", "required": ["sender", "kind", "title", "context"],
     "properties": {"sender": {"type": "string"}, "kind": {"enum": ["request", "summary", "report"]},
       "title": {"type": "string"}, "context": {"type": "string"},
       "options": {"type": "array", "items": {"type": "object", "required": ["title", "detail"],
         "properties": {"title": {"type": "string"}, "detail": {"type": "string"}, "recommend": {"type": "boolean"}}}},
       "recommendation": {"type": "string"}, "dedupe_key": {"type": "string"}}}},
  {"name": "niura_status",
   "description": "Read queue, quota, transport and alert status.",
   "parameters": {"type": "object", "properties": {}}}
]
```

```python
from examples.client import NiuraClient

niura = NiuraClient("http://127.0.0.1:8790")
res = niura.send({"sender": "Capy Agent · my-agent", "kind": "request", "title": "Pick the next step",
                  "context": "### Report\n- done", "dedupe_key": "turn-42"})
final = niura.wait(timeout=60)
```

A generic LangChain/CrewAI/OpenAI-style tool wrapper is just a thin function calling `NiuraClient.send`/`NiuraClient.status`; keep `dedupe_key` stable per logical turn so retries are idempotent.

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

## Docker Compose quickstart

```bash
# optional: copy secrets into ./secrets/ (0600) — never commit them
mkdir -p secrets && cp ~/.capy/niura/token.json secrets/ 2>/dev/null || true
docker compose up -d --build
curl -s http://127.0.0.1:8790/healthz
curl -s http://127.0.0.1:8790/v1/uptime
```

`docker-compose.yml` runs non-root, read-only rootfs, `cap_drop: ALL`, `no-new-privileges`, 256 MB limit, state in the `niura-data` volume at `/data/niura`; mount `config.env` / `token.json` / `router.env` read-only as shown in the comments. For a Workspace account set `NIURA_QUOTA_PROFILE: workspace` (or explicit `NIURA_DAILY_LIMIT`).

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
