# Phase 10-3: Investigate Graph Nodes — Explained Simply

## Overview

After the supervisor stations figure out *what* the ticket is about and *how urgent*
it is (Phase 10-2), the ticket moves to three new stations that ask a deeper question:
**"Who is the customer, what do we already know about this problem, and what should
we do first?"**

Think of it like a detective arriving at a scene. The supervisor has labelled the case
("this is a break-in") and set priority ("send someone now"). The investigator now needs
three things before taking action:

1. **Know the victim** — who are they, what coverage do they have, have they reported
   something like this before?
2. **Check the archives** — are there similar cases with known solutions?
3. **Form a theory** — what are the most likely causes, and what steps should be tried
   first?

These are our three **Investigate Nodes**: `customer_context`, `knowledge_retrieval`,
and `troubleshooting`. Together they turn a classified ticket into an informed
starting point for resolution.

---

## The Pipeline Story

Building on Phase 10-2's conveyor-belt analogy, here is the full journey so far:

```
Ticket arrives → Understand → Classify → Summarise → Customer → Knowledge → Troubleshoot → ...
     (Phase 10-2: Supervisor)                    (Phase 10-3: Investigate)
```

The same partial-dict contract is used: each station returns *only* the piece of
information it is responsible for. The Customer station returns `customer_context`;
the Knowledge station returns `knowledge`; the Troubleshooting station returns
`diagnosis`. Nobody overwrites anyone else's work.

The three stations form a **pipeline** — each one reads what the earlier stations
wrote:

- `knowledge_retrieval` reads the F2 classification from the supervisor to narrow
  its search
- `troubleshooting` reads *both* `customer_context` and `knowledge` to propose
  informed causes and steps

If an earlier station produced nothing (a blank customer ID, an unclassified ticket),
the downstream station simply degrades — it works with what it has. The ticket never
stops moving forward.

---

## Station 1 — "Who is Asking?" (`customer_context`)

This station looks up the customer by their ID from the ticket. It gathers everything
the support agent would normally have to look up across five different screens:

| Section | What it holds | Why it matters |
|---------|---------------|----------------|
| Profile | Name, company, email | Agents know who they are helping |
| Subscription | Plan tier, active status | A Premium customer with an outage gets different treatment |
| Previous tickets | Past support history | Is this a recurring issue? |
| Memory notes | Notes from past resolutions | "Customer prefers phone callback" or "uses legacy SSO setup" |
| Open incidents | Any ongoing service disruptions | The problem might not be on the customer's end |

The clever part: if any one section cannot be loaded (the customer record is missing,
the subscription service is down, the incident feed is unreachable), the station
**skips that section** rather than crashing. The ticket still gets the sections that
loaded successfully. `found=False` is a valid answer — it means "we checked and
there is nothing to show". A missing customer is not a failure; it is information.

---

## Station 2 — "What Do We Already Know?" (`knowledge_retrieval`)

This station acts like a librarian with a photographic memory. It performs two kinds
of search at the same time:

**Evidence search** — It searches the knowledge base (manuals, support articles,
runbooks) using a hybrid approach:
- **Semantic search**: finds articles whose *meaning* matches the ticket, even if
  the words are different ("can't log in" matches "SSO authentication failure")
- **Keyword search**: catches exact technical terms and error codes that must be
  matched literally

**Similar case search** — It looks through previously resolved tickets and finds
ones whose text overlaps with the current ticket (measured by Jaccard similarity —
"how many words do they share?"). This tells the agent: "We solved something like
this three days ago — here is what worked."

The results are returned as **cited evidence**: each finding points back to a
source article or ticket ID so the human agent can verify the reference. Nothing
is presented as "the AI says so" — everything is traceable.

Crucially, this node stores its output in a **typed slice** called `knowledge`,
not in a reducer field. Why? The retrieved articles can be large — sometimes the
biggest payload in the entire run. If it were a reducer, every later node would
copy those articles into the checkpointer after every step, wasting disk space and
time. The typed slice is replaced in-place — write it once, read it many times,
never duplicate it.

---

## Station 3 — "What Should We Try First?" (`troubleshooting`)

This is the detective's final briefing. It takes three inputs:

1. The ticket text (subject + body)
2. The customer context (from Station 1 — who they are, what they have, past history)
3. The knowledge findings (from Station 2 — what articles and past cases exist)

From these, it produces:

- **Probable causes**: "The most likely explanations, ranked by likelihood, are:
  (a) expired API token — matches three similar cases this week; (b) rate limit
  exceeded — the customer's tier allows 1000 calls/hour and they hit 997"

- **Numbered diagnosis steps**: "Step 1: check if the token expiry date is in the
  past. Step 2: verify the API usage dashboard shows calls within the limit…"

If the LLM is unavailable (for example, running in offline demo mode with no API
key), the node does not crash. It falls back to a **deterministic playbook** —
a pre-written set of standard troubleshooting steps for each ticket category.
For "login issue" the playbook says: check password reset, check MFA status,
check SSO configuration. For "billing" it says: check payment method expiry,
check invoice history, check plan limits. Every category has a fallback, so no
ticket ever reaches a dead end.

---

## Error Handling: Degradation, Not Crashes

A principle that runs through all three nodes: **degradation is data, not a crash**.

| Scenario | What happens | Why |
|----------|-------------|-----|
| Missing customer ID | `customer_context` returns `found=False` with empty sections | The classification still stands; the ticket continues |
| Knowledge base empty | `knowledge_retrieval` returns zero evidence and zero similar cases | Better to say "nothing found" than to invent an answer |
| LLM provider offline | `troubleshooting` falls back to the playbook | Every category has a manual fallback; no dead ends |
| Earlier node produced nothing | Downstream node works with defaults (`Category.OTHER`, empty context) | The pipeline never blocks waiting for a previous station |

The ticket **always moves forward**. A degraded run is still a run; a human can
read what was found and decide to retry or supplement manually.

---

## Why This Matters (Business Value)

**Before Phase 10-3**, a support agent picking up a ticket had to manually perform
all three of these investigation steps: look up the customer in the CRM, search the
knowledge base, search through old tickets, and figure out what to try. Each step
took 2–5 minutes across different tools.

**After Phase 10-3**, when the agent opens a ticket, they see:

- The customer's full profile, subscription status, and past history (all in one card)
- Links to relevant knowledge base articles with relevant quotes highlighted
- A list of similar resolved cases from the last 30 days
- A ranked list of probable causes and a numbered troubleshooting plan

All of this is computed in under 3 seconds, before the agent even sees the ticket.
What used to be 15 minutes of context-gathering is now instant.

---

## The Files We Created

| File | What it holds |
|------|---------------|
| `agents/nodes/investigate.py` | The three Investigate stations described above: `customer_context`, `knowledge_retrieval`, `troubleshooting` |
| `agents/nodes/__init__.py` | Updated node registry with the three new node IDs and their place in the route order |
| `backend/tests/workflow/test_nodes_investigate.py` | Automated tests proving these stations work correctly, including degraded-path tests |

The three specialist agents these stations call (`CustomerAgent`, `KnowledgeAgent`,
`TroubleshootingAgent`) were built in Phase 9 — this phase wires them into the graph.

---

## In a Nutshell

**Phase 10-3 built the investigation brain** — the part of the system that, after
the supervisor labels and prioritises a ticket, looks up *who* the customer is,
*what we already know* about the problem, and *what to try first*. It does this in
three stations that form a pipeline, each one reading the output of the ones before
it, each one degrading gracefully when information is missing, and all of them never
blocking the ticket from moving forward. The result: an agent opens a ticket and
sees a complete investigation briefing — not a blank page.
