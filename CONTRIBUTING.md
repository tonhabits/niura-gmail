# Contributing to Niura Gmail

Thanks for helping build Niura Gmail! It is a small, dependency-free Python project — contributions are easy to review and test.

## Ground rules

- **Python 3.9+ standard library only** for runtime code. No new runtime dependencies; test tooling must stay stdlib (`unittest`).
- Keep modules small and focused (see `docs/ARCHITECTURE.md`).
- Never commit secrets, tokens, `*.db`, spool payloads, `audit.log`, or `config.env` (see `.gitignore`).
- ZDR is a hard invariant: email content may only exist in the temporary spool and must be shredded after delivery or failure. Audit logs are metadata only.
- Do not weaken or delete existing tests. Add tests for every behaviour change.
- One logical change per pull request; describe behaviour in the PR body.

## Development setup

```bash
git clone https://github.com/tonhabits/niura-gmail
cd niura-gmail
python3 -m unittest discover -s tests -v
```

Run the daemon with the mock transport (never sends real email):

```bash
NIURA_TRANSPORT=mock NIURA_HOME=$PWD/.devstate python3 bin/niura-gmaild
python3 bin/niura-gmail-ctl quota
```

## Commit style

Use short imperative subjects, for example:

- `Add digest batching under quota pressure`
- `Fix backoff cap on retryable transport errors`
- `docs: document /v1/events fields`

## Pull requests

1. Fork or branch from `main` (`feat/...`, `fix/...`, `docs/...`).
2. Run the full test suite and keep it green.
3. Fill in the PR template: what changed, how it was verified, ZDR/security impact.
4. Link related issues.

Reviewers prioritise: correctness of queue state transitions, ZDR guarantees, secret hygiene, and test coverage.

## Reporting bugs / proposing features

Use the issue templates in `.github/ISSUE_TEMPLATE/`. For security issues, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## License

By contributing you agree that your contributions are licensed under Apache-2.0.
