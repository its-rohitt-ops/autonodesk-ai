# Phase 11 — Approval and Escalation: Explained

**For interview board members with no technical background.**

---

## What we built

Phase 11 gives the system the ability to **stop and ask a human for permission** before taking risky actions, and to **hand tickets to a human team** when the system isn't sure or the situation is dangerous.

Two real-world examples:

1. **Refund request (CD-1002):** A customer says "I was charged for 8 seats but I only use 5 — refund me." The AI investigates, confirms the refund is valid, but *pauses* and asks a human support agent: "Should I approve this refund?" The agent clicks "Approve" or "Reject." If approved, the refund executes.

2. **Security breach (CD-1005):** A customer says "I see suspicious logins from another country — possible breach." The AI classifies it as a security issue (high risk) and *escalates* — hands it directly to a human security team without trying to solve it itself.

---

## How it works in simple words

### The workflow now has a decision point

Before Phase 11, every ticket went through the same path: understand → investigate → suggest a fix → done. Now, after the system investigates, it looks at the situation and decides:

- **Low risk (no money, no account changes):** Go ahead and execute the fix automatically.
- **Medium risk (a refund, a password reset):** Pause and ask a human: "Approve this?" The human clicks yes or no, and then the system acts.
- **High risk (security breach, data loss, policy violation):** Hand it to a human team immediately.

### The approval gate

When the system wants to take a risky action (like issuing a refund), it:

1. Stops the workflow.
2. Creates a record: "Refund $120 for customer X, ticket CD-1002, waiting for approval."
3. Marks the ticket as "waiting on approval" in the database.
4. The ticket appears in the support agent's dashboard with a "Review and approve" button.

The human agent reviews the request, reads the AI's reasoning, and clicks **Approve** or **Reject**. If approved, the workflow resumes and executes the refund. If rejected, the ticket is escalated to a human team for a second opinion.

### The escalation path

When the system sees something dangerous (a security breach, a data-loss claim, a policy violation), it doesn't try to fix it. Instead:

1. It records the reason: "High risk — security escalation required."
2. It assigns the ticket to a human team (e.g., "security-escalations").
3. It marks the ticket as "escalated" in the database.
4. The ticket disappears from the automated queue and appears in the human team's queue.

### The memory note

After every ticket, the system writes a short note into the customer's memory: "On 2026-12-22, we issued a refund for ticket CD-1002 because the customer was overcharged." Next time that customer calls, the system remembers the history.

---

## The three new pieces

1. **`human_approval` node:** The pause point. Creates an approval request, stops the workflow, waits for a human decision, then resumes.

2. **`escalation` node:** The handoff point. Records the escalation reason and assigns the ticket to a human team.

3. **`memory_update` node:** The note-taker. Writes a short summary of what happened into the customer's long-term memory.

---

## Why this matters

- **Safety:** The AI never takes a risky action (like issuing a refund or changing account settings) without a human reviewing it first. This prevents accidental data loss or financial harm.
- **Trust:** Support agents see exactly what the AI decided and why. They can override it if the AI is wrong.
- **Compliance:** Security breaches and policy violations are handed to a trained human team, not solved by an algorithm that might miss something critical.
- **Auditability:** Every approval request, every escalation, every memory note is logged in the database. An auditor can review every decision the system made.

---

## Demo

The demo script (`scripts/demo_phase11.py`) runs two tickets end-to-end:

1. **CD-1002 (refund):** Starts the workflow, pauses at the approval gate, the script approves it, and the workflow resumes to execute the refund.
2. **CD-1005 (security breach):** Starts the workflow, routes directly to escalation, and the ticket is handed to the security team.

Run it with:

```bash
python scripts/demo_phase11.py --base-url http://localhost:8000
```

---

## Summary

Phase 11 added the **approval gate** and **escalation path** — the two safety mechanisms that let the system take risky actions *only* when a human says yes, and hand dangerous situations to human teams immediately. This is what turns an AI experiment into a production system that a business can trust.