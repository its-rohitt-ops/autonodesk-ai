# Phase 10-6: Workflow Tracer and Events API — Explained Simply

## Overview

Every earlier phase built a station on the conveyor belt: understanding the ticket,
classifying it, investigating it, planning the resolution. Phase 10-6 adds something
different — not a station on the belt, but the **camera that records every station**.

Before Phase 10-6, when the system processed a ticket, the only trace it left was the
final result. If something went wrong halfway through — the knowledge search timed out,
the AI call failed, a tool was refused — there was no record of *what happened, when,
and why*. When a support agent asked "why did the system propose a refund?", the only
answer was "trust it".

Phase 10-6 fixes that. Every meaningful step of every run is now written to a
permanent log — the `workflow_events` table — so that:

1. **Agents can watch a run live** — which step is running right now, which finished,
   how long each took.
2. **Nobody has to trust the black box** — every decision can be traced back to the
   evidence that produced it (requirement F13 in the project spec).
3. **The log is safe to keep** — it stores labels, timings and counters, never the
   customer's ticket text and never the AI prompts (requirement N7), and telemetry can
   never break a customer ticket, even if the logging database itself is down.

---

## The Black Box Problem

Think of the workflow like a kitchen. Phase 10-5 wired the ovens, grills and pass
together. But until now, when a dish came out wrong, there was no way to know which
station dropped the ball — or whether the cook even looked at the ticket.

The tracer is the kitchen's **order ticket printer**: every station prints a slip when
it starts and another when it finishes, and the manager can reconstruct the whole
service from the slips. The key difference from a real kitchen: the slips never
contain the customer's phone number or the recipe secrets — just "Order #42, grill
station, started 12:01, finished 12:03".

---

## The Two Faces of a Tracer: Recorder and Blank Sheet

The tracer comes in two forms, and the choice between them is the whole design:

| Form | What it does | When it is used |
|------|--------------|-----------------|
| `DbTracer` (the real recorder) | Writes an event row to the database after every step | Whenever the run belongs to a real workflow run in the database |
| `NullTracer` (the blank sheet) | Does nothing at all, silently | Whenever the run has no database identity — tests, experiments, graphs run by hand |

The decision is made by one small function, `tracer_for(state)`, which every station
calls at the start of its work. It looks for the run's identity card (the
`workflow_id`) in the state:

- **Identity card present** → hand back the real recorder. Every step is logged.
- **Identity card missing or malformed** → hand back the blank sheet. The station
  works exactly as before; nothing is logged because there is nothing to log it under.

This is why the existing tests kept passing unchanged: when a test runs a node
directly, the state has no identity card, so the node silently gets the blank sheet.
The production path — the service that starts a real run — always writes the identity
card first, so production always gets the recorder. No node code had to change to
support this; the choice happens in one place.

---

## What a Recorder Writes: Four Kinds of Slip

The real tracer records four kinds of events, each as a row in the `workflow_events`
table:

| Event | When it is printed | What it carries |
|-------|--------------------|-----------------|
| `node_started` | A station begins its work | The station's name |
| `node_completed` | A station finishes | Its name — the sequence and timestamps tell the story |
| `node_failed` | A station crashes | Its name and a short (truncated) reason |
| `llm_called` | A station used the AI model | Which step, the label of the answer, token counts and estimated cost |
| `tool_called` | A station used a tool | Which tool, whether it succeeded |

Two details make this more than a diary:

**Cost and tokens live on their own columns.** When the AI is called, the token counts
and estimated dollar cost are written into dedicated `tokens_in`, `tokens_out` and
`cost_usd` columns — not buried inside a text blob. That means the company can answer
"what did this workflow cost?" with a simple database query, and later track the
business metric "percentage of tickets resolved without human edits" with real data.

**Sequence numbers are automatic.** Every row for a run gets the next number in line.
Replaying the events in order reconstructs exactly what the run did, step by step —
which is what the ticket screen's live progress panel (Phase 13) will display.

---

## Rule 1 — Telemetry Never Breaks a Run

The single most important rule of Phase 10-6, stated in the project spec:
**telemetry never raises.** A tracer that crashes must never take a customer's ticket
down with it. Three layers enforce this:

1. **The recorder writes off the main road.** Database writes happen on a separate
   worker thread, so a slow database slows the *log*, never the workflow.
2. **Every method swallows its own errors.** If the database is down, the recorder
   logs a warning and moves on. The workflow proceeds as if nothing was being recorded.
3. **Missing data stays missing.** If a token count is unknown, the column is left
   empty — never filled with a fake zero that would corrupt the cost statistics.

A test proves the guarantee end to end: a deliberately broken tracer is injected into
a node, and the node still produces its full result with an empty error list. A bad
logging day is a bad logging day — not a lost customer ticket.

---

## Rule 2 — The Log Is Safe to Keep

The events table is permanent and auditable, so it must never leak:

- **No ticket text.** The events for a run never contain the customer's message.
- **No prompts.** The AI's input prompts never leave the process.
- **No secrets.** A scrubber (built in Phase 7) stands between any payload and the
  database, so even an accidental credential in a tool result never reaches a row.

Only labels ("understand_ticket"), counters (120 tokens in, $0.0012) and short,
truncated reasons are stored. The tests assert this directly: after a full run, the
serialized event log is checked for the ticket's text and for a planted secret — and
neither appears anywhere.

---

## How It Fits Together

```
Service starts a run ──► workflow_id written into the state (the identity card)
        │
        ▼
Every station calls tracer_for(state)
        │
   ┌────┴─────┐
   │          │
has card?  no card?
   │          │
   ▼          ▼
DbTracer   NullTracer
   │        (does nothing)
   ▼
worker thread ──► workflow_events table
                   (sequence, node, type, tokens, cost — never text)
        │
        ▼
GET /tickets/{id}/events ──► the ticket screen's live timeline (Phase 13)
```

The events API endpoint itself (`GET /tickets/{id}/events`) was already built in an
earlier phase — it reads the table. Phase 10-6 is what puts rows *in* the table. The
contract between the two ends was fixed before either side existed, so the producer
and the consumer meet without a single new interface.

---

## Why This Matters (Business Value)

**Before Phase 10-6**, the platform was fast but silent. A wrong answer was
unexplainable, a failed run was invisible, and the cost of running the AI was a
mystery.

**After Phase 10-6**:

- A support agent opening a ticket sees *exactly* what the system did, step by step,
  with timings — the evidence behind every proposal.
- An engineer debugging a bad run replays the event sequence and finds the station
  where the story went wrong.
- The business gets hard numbers: tokens and cost per run, which stations are slow,
  how often tools fail.
- And the guarantee stands: **none of this can ever fail a customer ticket**, and
  none of it stores anything private.

---

## The Files We Changed

| File | What it holds |
|------|---------------|
| `agents/nodes/tracing.py` | The whole phase: `NullTracer`, `DbTracer`, the identity-card check (`resolve_run_id`), and the `tracer_for` selector |
| `agents/nodes/supervisor.py` | The three Supervisor stations now print their slips (started / AI-called / completed) |
| `agents/nodes/investigate.py` | The three Investigate stations now print their slips |
| `agents/nodes/resolution.py` | The three Resolve stations now print their slips, including the tool calls in Execute |
| `backend/tests/workflow/test_tracing.py` | 13 automated tests: selection, writes, safety rules, privacy — all offline |
| `backend/tests/workflow/test_nodes_supervisor.py` | Seam tests retitled to reflect that the real tracer now exists |

Nothing else changed: the graph, the state, the API contract and every other phase's
tests are untouched. That is the point of a seam — the recorder plugs into a socket
that was already there.

---

## In a Nutshell

**Phase 10-6 turned the black box into a glass box.** Every station of the workflow
now prints a permanent, sequenced slip — start, finish, AI call with its cost, tool
use with its outcome — into a database table the ticket screen can replay live. The
recorder is chosen once, by whether the run has a database identity; it writes from a
side thread, swallows every failure, and stores only labels and counters — never the
customer's words. The result: every AI decision is explainable, every run's cost is
measurable, and the logging itself can never hurt a ticket.