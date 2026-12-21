# Phase 6 — Tools and Mocks (Explained Simply)

*Written for an interview board. No jargon — every piece is described with an everyday picture.*

---

## What Phase 6 is, in one sentence

We gave the AI a **toolbox** — a fixed list of jobs it can ask the system to do — and put a **safety guard** on the door of that toolbox, so anything that costs money or changes a customer's account has to be approved by a human first.

Phase 5 taught the system *how to answer*. Phase 6 teaches it *what it is allowed to do* — and just as importantly, what it is **not** allowed to do on its own.

---

## The problem in everyday words

Imagine a brand-new help-desk employee on their first day. You wouldn't hand them the master keys on day one. You'd say:

- "You can **look things up** freely — customer details, past tickets, the help centre."
- "You can **update a ticket's notes** — that's bookkeeping."
- "But if a refund is involved, or anything that changes a customer's account — **you must ask your manager first.**"

Phase 6 is exactly this rulebook, turned into software:

1. **The toolbox** (`registry.py`) — the one place where every tool is listed and every tool request goes through.
2. **The rulebook** (`policy.py`) — which tools are safe to run freely, and which need a manager's yes.
3. **Five "look-up" tools** (`support_tools.py`) — read things, change nothing.
4. **Four "do" tools** (`write_tools.py`) — change things; two of them are guarded.
5. **The pretend phone calls** (`integrations/`) — the parts that *would* talk to real email, chat and billing systems, replaced by honest in-memory mocks so the whole platform runs offline, with no accounts and no money.

```text
   AI agent wants to do something
            │
            ▼
   ┌─────────────────────────┐
   │  TOOLBOX DOOR           │   registry.py — the ONLY entrance
   │  "Which tool? What for?"│
   └───────────┬─────────────┘
               │
               ▼
   ┌─────────────────────────┐
   │  THE RULEBOOK CHECK     │   policy.py — reads? go ahead.
   │  Safe or needs a boss?  │   Money / account? wait for a human.
   └───────────┬─────────────┘
               │
        ┌──────┴───────┐
        ▼              ▼
   LOOK-UP TOOLS    DO TOOLS
   (5, always OK)   (4; two guarded)
        │              │
        ▼              ▼
   Read the        Write a record
   database        (a request row —
                   never the money itself)
```

---

## Component 1 — The Toolbox (`backend/app/tools/registry.py`)

### What it does

There is exactly **one door** into the system's actions. Every tool — even ones invented later — has to go through `ToolRegistry.execute()`. Nothing else may call a tool directly.

Why that matters:

- **One checkpoint, not a hundred.** If a new tool is added, the safety rules automatically apply. Nobody has to remember to protect it.
- **No crashes leak out.** If a tool fails — database down, missing record — the registry turns the failure into a simple "this failed" result. The AI workflow never crashes because a tool had a bad day.
- **Everything runs on a timer.** Each tool gets `TOOL_TIMEOUT_SECONDS` (default 30 s) to finish. A stuck tool is cancelled, not waited on forever.
- **Invented tools don't work.** If someone asks for a tool that was never registered, the door shuts. An unknown tool needs approval *and* still isn't found.

The uniform answer shape is `ToolResult`: either `ok=True` with data, or `ok=False` with a reason. Callers only ever ask "did it work?" — they never deal with raw exceptions.

---

## Component 2 — The Rulebook (`backend/app/tools/policy.py`)

### What it does

A single table that says, for every tool, two questions: *does this change anything?* and *does a human have to approve it first?*

| Tool | Changes anything? | Needs approval? |
|---|---|---|
| get_customer, get_subscription, get_ticket_history, search_docs, check_service_status | No | No — reads only |
| update_ticket | Yes (ticket notes/status) | No — bookkeeping |
| create_escalation | Yes (escalates a ticket) | **No — the safe path** |
| reset_demo_setting | Yes (workspace settings) | **Yes** |
| create_refund_request | Yes (money-adjacent) | **Yes** |
| *any tool not in the table* | assumed yes | **Yes** |

Two design points worth saying out loud:

1. **Escalation is never blocked.** Handing a problem to a human is the safe direction. A rulebook that delays help would be backwards, so `create_escalation` is deliberately approved-free.
2. **The refund settings are conservative by default.** Two settings — `APPROVAL_REQUIRED_FOR_REFUNDS` and `MAX_REFUND_WITHOUT_APPROVAL` — decide whether a small refund could skip the boss. Out of the box both say "always ask." The platform never moves money zero-touch by default.

The rulebook is a frozen, testable object — the same verdict the registry enforces is what the introspection routes will show in the UI later.

---

## Component 3 — The Five Look-Up Tools (`backend/app/tools/support_tools.py`)

Each is a small, named job the AI can ask for at any time, none of which writes anything:

1. **`get_customer`** — "Who is this person? What plan are they on? Are they an enterprise customer?"
2. **`get_subscription`** — "How many seats, what price, is the account active?"
3. **`get_ticket_history`** — "Has this customer written before? What went wrong last time?"
4. **`search_docs`** — "What does the official help centre say about this?" (this is the Phase 5 pipeline, now callable as a tool).
5. **`check_service_status`** — "Is anything broken on our side right now?" It reads open incidents and answers `operational`, `degraded` or `outage`.

Together these are how the AI *investigates* before it answers — the same five questions a good human agent asks in the first two minutes.

---

## Component 4 — The Four "Do" Tools (`backend/app/tools/write_tools.py`)

1. **`update_ticket`** — updates status and summary. Bookkeeping only; no approval.
2. **`create_escalation`** — records that a ticket goes to a named team (security, data-loss, billing disputes). Safe direction, no approval.
3. **`reset_demo_setting`** — resets a workspace's demo settings. Touches account state → **approval required**.
4. **`create_refund_request`** — and this is the one the whole phase is famous for.

### The refund tool, in detail

Notice what it does **not** do: it never touches money. It writes a **request record** — a row in the database saying "a refund of X for ticket Y is proposed, awaiting approval." When a human later clicks Approve, the refund gets executed through the *same* toolbox door, with the approved flag set.

So the money path always looks like:

```text
  AI proposes refund ──► request row ("pending approval")
                              │
                              ▼
                     human reviews, clicks Approve
                              │
                              ▼
      refund executes through the same registry, now approved
```

The test suite proves the important half: **calling the refund tool without approval writes literally nothing.** Not a row, not a partial record.

---

## Component 5 — The Pretend Phone Calls (`integrations/`)

In a real product, the platform would talk to an email service, a chat service (like Slack), a billing system and workspace administration. In this demo version, none of those exist as real connections — and that's deliberate (the project spec's #1 non-goal: no real emails, no real refunds).

So the integration layer is built as three honest pieces:

1. **`protocols.py` — the shape of the phone.** Each service is described only by *what you can ask it* ("send a reply", "file a refund request"). It's a contract, not an implementation.
2. **`mock/services.py` — the pretend colleague.** Four in-memory adapters that *record* what they were asked to do (in a list) and answer immediately. Nothing leaves the process; no network, no API key.
3. **`factory.py` — the phone directory.** One getter per service. Today every getter returns the pretend colleague. When a real adapter exists (Phase 14+), **only the directory changes** — every piece of code above keeps dialling the same shape.

This is the classic "dependency on an interface, not an implementation" idea, and it means the demo is fully offline (requirement F14) while the upgrade path costs one file.

---

## How it all fits together

```text
        AI workflow (Phase 9-10, later)
                 │  "I want to run: search_docs"
                 ▼
        ┌──────────────────┐
        │   TOOLBOX DOOR   │  registry.py
        │  timeout · errors│
        └────────┬─────────┘
                 ▼
        ┌──────────────────┐
        │    RULEBOOK      │  policy.py — reads OK · refunds guarded
        └────────┬─────────┘
                 ▼
   ┌─────────────┼──────────────────┐
   ▼             ▼                  ▼
LOOK-UP TOOLS   WRITE TOOLS     INTEGRATIONS
support_tools   write_tools     protocols → mock → factory
   │             │                  │
   ▼             ▼                  ▼
 repositories   repositories      in-memory records
 (read only)    (request rows)    (no network, ever)
```

### The demo checkpoint (what a reviewer can see with their own eyes)

1. Ask the system to run `create_refund_request` on a ticket — **without approval**.
2. Result: refused, with the reason "requires human approval."
3. Check the database: **zero refund rows.** Nothing was written.
4. Approve it, and only then does the request execute.

---

## Why this phase matters

- **Safety is structural, not remembered.** The guard is at the one door, not scattered through the AI's prompts. A prompt can be talked out of its rules; a registry door cannot.
- **Failures are data.** A broken tool becomes `ok=False`, so one bad tool call can never take down the workflow.
- **The demo runs anywhere.** Mocks mean the entire platform works offline — on a laptop, in CI, on the interview board — with no accounts, no money and no keys.
- **The upgrade path is priced in.** Real email, real billing: one factory file changes. The architecture already paid for it.

Phase 6 ends with nine tools, one guarded door, and 37 new tests (518 total in the suite) proving every rule holds.