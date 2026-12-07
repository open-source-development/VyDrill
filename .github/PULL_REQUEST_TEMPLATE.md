<!--
Thank you for contributing to VyDrill.

Keep this description short and concrete. "Fixed the bug" is not a
description; "the downloaded file survives a rename because the library row
stores the path, not the name" is.
-->

## What this changes

<!-- One paragraph. What is different after this pull request? -->

## Why

<!-- The problem this solves. Link the issue if there is one: "Closes #123". -->

## How it was verified

<!--
The checks that were run, and what was observed. Examples:

- `pytest` — 802 passed
- `npm --prefix apps/desktop/frontend run typecheck`
- launched the built bundle and completed a real download job
-->

```text
<!-- paste the relevant output here -->
```

## Checklist

- [ ] The change does one thing, and the description explains why.
- [ ] New behaviour has a test. A bug fix has a test that fails before the fix.
- [ ] `pytest`, `ruff check .` and `mypy` pass.
- [ ] `npm --prefix apps/desktop/frontend run lint`, `run typecheck` and `test` pass,
      if the interface was touched.
- [ ] The compiled interface under `apps/desktop/shell/vydrill_desktop/static/` was
      rebuilt and committed, if the interface was touched.
- [ ] No secrets, certificates, private keys or `.env` files are included.
- [ ] The licence terms in `LICENSE` are accepted for this contribution.
- [ ] The documentation was updated where the behaviour changed.
