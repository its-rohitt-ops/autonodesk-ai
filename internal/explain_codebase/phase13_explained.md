# Phase 13 — The Ticket Workflow Screen, in Simple Words

## What this phase is

Phase 12 built the building. Phase 13 furnished one room in it: the
ticket screen where a support agent does their real work.

Think of the whole system as a reception desk in a hotel. In Phase 12 we
built the desk, the sign-in book, and the list of rooms. In Phase 13 we
opened **one room** — a single customer complaint — and put everything an
agent needs inside it:

- the customer's original message,
- a live checklist showing the AI working through the problem,
- what the AI found (what kind of problem, what probably caused it,
  and a draft reply),
- buttons to start the AI, to approve or refuse its risky ideas, to
  write a reply, to ask the customer more questions, and to hand the
  ticket to a specialist team,
- and a log of everything that happened, with timings and costs.

That one screen is the heart of the product. If this screen works well,
the rest of the console is just navigation to it.

## The story of one ticket

Imagine a customer writes: "We were charged for 8 seats but only use 5.
Please refund us." An agent opens the ticket in Phase 13's screen.

**Step 1 — The agent presses "Run AI workflow."**

The screen sends one short message to the backend. The backend answers
immediately: "Got it, I am starting." The real work happens in the
background, so the agent is not left staring at a frozen page.

**Step 2 — The checklist starts moving.**

The screen looks at the backend every two seconds and asks: "How far has
the AI got?" The checklist — 12 steps — ticks forward on its own:

1. Understand the ticket
2. Classify it and judge how serious it is
3. Load the customer's history
4. Search the help articles
5. Work out the likely cause
6. Draft a resolution plan
7. Risk check
8. Escalation check
9. Human approval (pauses here if needed)
10. Execute the resolution
11. Write a summary of the ticket
12. Remember the outcome for next time

The agent watches the work happen instead of guessing whether anything
is happening. It is like watching a progress bar on a download, except
each step means something real.

**Step 3 — The AI finds something risky.**

A refund costs money. The rules say a human must approve any action that
costs money or touches an account. So the workflow **pauses** at step 9
and waits. The screen shows the draft refund plan and two buttons:
**Approve** and **Reject**. The agent reads, decides, and clicks.

- If the agent approves, the workflow wakes up and finishes the job.
- If the agent refuses, the workflow stops and hands the ticket to a
  human team instead.

The AI can never spend money on its own. That pause is the whole point
of the design — automation with a human always in charge of the risky
part.

**Step 4 — The agent writes the final reply.**

The AI drafts a reply, but the draft is only a draft. The agent reads it,
edits it if needed, and presses **Send reply**. Only then does the
customer hear anything. The AI prepares; the human decides.

## Why there are three kinds of people

The same screen looks different depending on who logs in:

- **Viewer** (read-only): sees everything, can press nothing. Every
  button is greyed out. This is for managers and auditors who want to
  watch, not touch.
- **Agent**: can run the workflow, approve or reject, reply, ask
  questions, and escalate.
- **Admin**: everything the agent can do, plus housekeeping elsewhere.

This is not just decoration. The backend checks the role again on every
single request. Even if someone tricks the screen into sending a
request they should not make, the backend refuses it. The screen
hiding a button is politeness; the backend refusing is the actual
security.

## What the agent can ask the customer

Sometimes the AI and the agent both need more information — "Which
browser are you using?" The screen has a form for that: one question
per line, up to ten. Sending it writes the questions into the
conversation and moves the ticket to "waiting on customer", so nobody
chases a case that is already waiting for an answer.

## Escalating

Some tickets are too big for the AI or the agent: a possible security
breach, lost files, a dispute about a charge. The agent can press
**Escalate** with a reason and a priority, and the ticket goes to the
specialist team "support-escalations". The screen does not try to be
smarter than a human team — it hands over cleanly, with the reason
written down.

## What if the connection drops?

The screen refreshes itself every two seconds. If the connection drops
mid-run, the screen does **not** go blank. It keeps showing the last
data it received and shows a small banner: "Connection lost. Showing
the last data we received." The moment the connection returns, the
checklist resumes. A dropped connection is a hiccup, not a disaster.

## What this phase deliberately did NOT do

- It did not change the AI. Every button on this screen calls an
  endpoint that already existed from earlier phases. Phase 13 is the
  join: the console shell meets the approval workflow. The only
  backend change was one small fix, described below.
- It did not send real emails or issue real refunds. Those are still
  simulations, as in every phase.
- It did not add a second way to do anything. One screen, one set of
  buttons, one place where the rules live.

## How we know it works

- 22 frontend tests pass, including new tests for the two decisions
  the screen makes on its own: when a workflow is "busy" (so the Run
  button stays off) and when an approval is pending (so Approve and
  Reject appear).
- The production build compiles cleanly.
- The backend's 901 tests pass (898 from before, plus 3 new ones for
  a bug found while testing).
- The screen was checked in a real browser: the page loads, the
  checklist renders, and the action panels appear for an agent.

One bug was worth catching. When we tested the whole flow live — run
the ticket, watch it pause, approve it — the pause happened, but the
screen never showed the Approve button. The reason: the pause message
carried the approval number, but when the backend saved the pause it
threw that message away. The screen could only see what the backend
saved, so it never knew there was anything to approve. The fix was
small: keep the approval number when saving. Now the button appears
the moment the AI waits for a human, exactly as it should.

## One-sentence summary for the board

Phase 13 turned a read-only ticket page into the working desk of a
support agent: run the AI, watch it work, approve only the risky
parts, write the final reply yourself, and hand over cleanly when a
human team is needed.
