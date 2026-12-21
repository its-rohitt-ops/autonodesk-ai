"""CloudDesk integration layer (CLAUDE.md §4.2, P6-4).

``protocols`` — the shapes external services must have.
``mock.services`` — the in-memory adapters v1 runs on (F14: offline, no API key).
``factory`` — the single getter that picks an adapter; callers depend only on
the protocols, so a real adapter slots in without touching tool code.
"""