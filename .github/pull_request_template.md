## Summary

<!-- What does this PR change and why? -->

## Verification

- [ ] `python3 -m unittest discover -s tests -v` passes
- [ ] Added/updated tests for the change
- [ ] Updated docs / CHANGELOG if behaviour changed

## ZDR & security checklist

- [ ] No email content is persisted outside the temporary spool (shredded after send/fail)
- [ ] Audit log stays metadata-only
- [ ] No secrets, tokens, `*.db`, spool payloads, or `audit.log` in the diff
- [ ] User-provided text is escaped in rendered HTML
