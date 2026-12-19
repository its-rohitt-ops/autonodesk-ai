---
title: "Security Incident Reporting"
category: "security"
tags: ["security", "breach", "unauthorized access", "incident", "api key leak"]
summary: "How to report a suspected breach or unauthorized access, what CloudDesk does first, and how accounts are secured during investigation."
---

# Security Incident Reporting

## Report a suspected breach immediately

Send an email to the security address listed in the ticket templates, or open
a ticket with category *security*. Include: the affected accounts, the observed
activity (unknown logins, new API keys, changed settings) with timestamps (UTC),
and what you have already done (password resets, key revocations).

Security tickets follow the platform's security policy and are **always
escalated to the security team** — no automated workflow closes one.

## What happens first

1. **Containment offer.** We can freeze sessions, revoke API keys, and require
   fresh MFA on affected accounts while you investigate. Say the word and we
   act within the hour.
2. **Activity review.** We pull sign-in logs, key-usage logs, and settings
   changes for the reported window and share findings.
3. **Credential rotation.** Reset every password on affected accounts and
   rotate every API key the account issued. Assume leaked credentials are
   compromised until proven otherwise.

## After the incident

- Re-enable MFA enforcement for all members; security policy settings can lock
  this workspace-wide. Rotate every API key too — a leaked key is the most
  common persistence mechanism in these incidents.
- Review the audit log for changes made during the window.
- Ask for a written incident summary listing timeline, actions, and residual
  risk.

## Regulated data

If the affected data includes healthcare, financial, or personal data of
customers, tell us in the first message: those cases have additional notification
and documentation steps that depend on your jurisdiction, and the security team
assigns a compliance reviewer.