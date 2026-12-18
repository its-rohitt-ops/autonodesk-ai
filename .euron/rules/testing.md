- When the project already has tests, run the ones that cover your change and fix failures before finishing.
- When the project already has tests, a bug fix gets a test that fails without the fix.
- Docs, comments and docstring-only changes need no new tests; run the doctest or docs build if the project has one.
- When the project has no test framework, do not add one or any new dependency for a fix: verify another way
  (build, a quick script, the running app) and offer to add tests in one line.
- Tests must be deterministic: no network, no real external services, no sleeps; use the existing fixtures and mocks.
- Use the test framework already in the project; do not add a new one.
