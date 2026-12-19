---
title: "Payment Disputes and Unauthorized Charges"
category: "billing"
tags: ["billing", "dispute", "chargeback", "unauthorized charge", "invoice"]
summary: "How CloudDesk investigates disputed or unrecognized charges, what evidence we review, and how disputes interact with escalation."
---

# Payment Disputes and Unauthorized Charges

## Opening a dispute

Open a ticket with category *billing* and state clearly that the charge is
disputed. Include the invoice number, the disputed line item, and who on your
side would have approved a charge of that kind. Disputes are **policy-gated
escalations**: they go to the billing team and cannot be auto-resolved.

## What we investigate

For each disputed charge we review:

1. **Seat history** — which users accepted invitations in the period, when,
   and from which admin accounts.
2. **Plan changes** — upgrades, downgrades, and mid-cycle additions with their
   approval trail.
3. **Payment method changes** — any card or bank details changed during the
   period, and from which account session.
4. **Usage signals** — activity from seats beyond the ones you recognize.

## Outcomes

- **Charge was authorized and used** — we present the evidence trail; the
  decision to pursue a bank dispute remains yours.
- **Charge was not authorized** — we reverse it, issue a credit, and review how
  an unauthorized change passed (often a compromised admin session; see the
  security incident article).
- **Partial** — prorated correction when the seat count was wrong but some
  usage was real.

## While the dispute is open

Keep the ticket open until finance confirms the outcome — disputes are never
closed automatically, and closing early can stall the bank-side process. Do
not remove the payment method while a dispute is open. If you have already
filed with your bank, tell us the case reference so both investigations line
up.