# Phase 12 — Console Shell: Explained

**For interview board members with no technical background.**

---

## What we built

Phase 12 builds the **window the support team looks through**.

Until now, the system was a powerful engine with no dashboard: it could investigate tickets, search the knowledge base, and wait for a human to approve a refund — but the only way to see any of that was to call it from code, like a mechanic testing an engine with a screwdriver.

Phase 12 gives the team a **web console**: a friendly set of screens a support agent opens in a browser, signs into, and uses to see tickets, customers, knowledge, approvals and escalations — the same screens a real support team would use every day.

Two real-world examples:

1. **Morning triage:** Sam signs in as an agent, opens the Tickets screen, filters to "high severity, new", and sees the 13 demo tickets with their status and category. He clicks one and watches the AI's 12 steps — understand, investigate, propose a fix, wait for approval — as they happen.
2. **A refund decision:** A refund for ticket CD-1002 is waiting on approval. Sam sees it in the Escalations screen, reads what the AI proposed, and — in the next phase — will click Approve or Reject. Until then, he can see it clearly, but he cannot press the button yet. That restraint is deliberate.

---

## How it works in simple words

### The console is a separate shop window

The backend (the engine) and the frontend (the console) are two separate programs that talk to each other over the network, the same way a web shop talks to its warehouse. The console never touches the database directly. It asks the backend politely through a set of well-known questions ("Give me all tickets", "Who am I?"), and the backend answers with clean, predictable data. This separation means we can restyle the console without touching the engine, and test each side on its own.

### The front door: signing in

The console has three demo identities, one for each kind of person:

- **Ada Admin** — everything, including rebuilding the search index.
- **Sam Agent** — can run workflows, reply to customers, and approve decisions.
- **Vic Viewer** — can only look. He sees everything but cannot change anything.

Signing in is a one-click demo choice (no passwords in this demo). The backend gives back a pass — a signed token — and the console keeps it in the browser to show on every request. If the pass expires, the console quietly sends the person back to the sign-in screen.

### Three roles, three levels of permission

The same ladder as the backend: viewer < agent < admin. The console hides or disables buttons a person should not press — a viewer sees the "Run AI workflow" button greyed out with a note saying why. But the console is only the *politeness* layer: the backend re-checks every request and refuses anything it should not do. A clever person editing the browser cannot cheat the backend.

### The navigation is declared once

The sidebar menu — Dashboard, Tickets, Customers, Knowledge, Escalations, Agents, Audit, Settings — comes from a single list. Change the list once and the whole console updates. There is no second copy of the menu hiding somewhere that can drift out of sync.

### One shared toolkit for all screens

Every screen uses the same small set of building blocks: the same buttons, the same coloured status badges ("critical" is always red, "resolved" always green), the same loading spinner, the same "nothing here yet" message, and the same error box. Agents learn the console once and every screen feels familiar.

### The typed API client — a translator that catches mistakes early

The console talks to the backend through a single typed client. "Typed" means every question and answer is described in advance: a ticket always has a number, a subject, a status from a fixed list. If a screen asks for a field that does not exist, the tooling complains while we are still writing code — not when a customer complains. This client also handles the boring, dangerous details: attaching the pass, redirecting when the pass expires, and turning "could not reach the server" into a clear banner instead of a blank page.

### Live screens that refresh themselves

The ticket screen is special: while a workflow runs, it re-asks the backend every 2 seconds and the 12-step progress list advances live — like watching a progress bar on a toaster. If the connection drops, the screen keeps showing the last good information and shows a yellow "Connection lost" banner instead of going blank.

### Honest placeholders

Some screens — Agents, Audit, Settings — are typed and built, but their backend questions do not exist yet (they arrive in Phase 13). Instead of pretending, those screens say plainly: "This page is waiting on its backend route." No fake data, no half-answers. The console only shows what is true.

---

## The four parts of the phase

1. **The shell (P12-1):** The frame of the console — layout, navigation, shared buttons and badges, and a home page. It looks like a real product before a single screen is wired.
2. **The typed client (P12-2):** The translator between console and backend — types, one API client, polling hooks, and date/number formatters. Every screen uses it; none talk to the backend directly.
3. **Login and roles (P12-3):** Demo sign-in, the pass kept in the browser, a guard that keeps logged-out people out of the console, and the role ladder that decides which buttons are enabled.
4. **Read-only pages (P12-4):** Dashboard, Tickets, Customers, Knowledge, Escalations, Agents, Audit, and Settings — all reading live data, all read-only. No buttons that change anything yet; those arrive in Phase 13 with the approval screen.

---

## Why this matters

- **Agents see what the AI did:** Not a black box. Every ticket screen shows the 12 steps, the evidence the AI found, and the conversation history.
- **Safety by design:** Viewers can look but not act. The backend double-checks every permission, so the console's politeness is never the only guard.
- **Honest about what is real:** Screens that wait on the backend say so. Recruiters and managers can tell exactly which parts are finished.
- **Built to change:** One navigation list, one API client, one set of shared components — a new screen is a day's work, not a rewrite.

---

## Demo

1. Start the backend (`make dev` or the uvicorn command from the README) and the frontend (`cd frontend && npm run dev`).
2. Sign in as **Sam Agent**, open **Tickets**, and click **CD-1002**.
3. Watch the 12 workflow steps, the conversation, and the events update live.
4. Sign out, sign in as **Vic Viewer**, and notice the action buttons are disabled — and that the backend would refuse them anyway.
