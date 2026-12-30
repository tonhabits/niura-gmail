# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x (pre-release) | Yes |

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Use GitHub's private vulnerability reporting on this repository (Security → Report a vulnerability) with:

- affected version / commit,
- reproduction steps or a proof of concept,
- impact assessment (confidentiality, integrity, availability),
- whether ZDR or secret handling is involved.

You can expect an initial response within a few days.

## Security design notes

- The daemon binds to `127.0.0.1` by default. If you expose it, set `NIURA_API_TOKEN` (every endpoint except `/healthz` requires `Authorization: Bearer <token>`).
- Secrets (`NIURA_WEBAPP_TOKEN`, `NIURA_API_TOKEN`, future OAuth refresh tokens) should live in environment variables, a `0600` `config.env`, or `0600` token files under `NIURA_HOME` (`0700`). They are redacted from `repr()`, logs, audit entries, and API responses.
- Spool payloads are `0600`, overwritten with zeros and unlinked after delivery/failure/retry exhaustion.
- The audit log is `0600` and whitelists metadata fields only (hash, size, status, time, transport, error code).
- All user-provided text is HTML-escaped before rendering; inline markdown supports only bold, inline code, and `https://` links.
- Request bodies are capped (4 MiB HTTP, 2 MiB payload).

## Out of scope

- Content present in the recipient Gmail mailbox after delivery (that is the purpose of the gateway).
- Vulnerabilities in the Google Apps Script web app or Google APIs themselves.
