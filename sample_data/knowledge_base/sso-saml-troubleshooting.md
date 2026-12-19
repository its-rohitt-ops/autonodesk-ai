---
title: "SSO and SAML Troubleshooting"
category: "login_issue"
tags: ["sso", "saml", "okta", "azure ad", "identity provider", "redirect loop"]
summary: "Diagnosing SSO failures: redirect loops, assertion errors, clock skew, and what to check on the identity provider and CloudDesk sides."
---

# SSO and SAML Troubleshooting

## How CloudDesk SSO works

CloudDesk supports SAML 2.0. Your identity provider (Okta, Entra ID, etc.)
signs an assertion that CloudDesk validates: signature, audience, recipient,
and a 5-minute clock-skew window. A valid assertion creates or matches the
user by email.

## Redirect loop after sign-in

A redirect loop back to the sign-in page almost always means the assertion was
rejected after successful IdP authentication. Check:

1. **Audience and recipient.** Both must exactly match the Entity ID CloudDesk
   shows under **Admin → Security → SSO** (including the trailing slash).
2. **Clock skew.** More than 5 minutes of drift between the IdP and CloudDesk
   rejects the assertion. Check the IdP server time and NTP.
3. **NameID format.** CloudDesk expects a persistent or email-format NameID.
4. **Signed assertions.** If your IdP rotates signing certificates, upload the
   new certificate in the SSO settings before the old one expires.

## "User not provisioned" errors

When SSO succeeds but the account does not exist, provisioning depends on your
domain settings. Admins can enable *JIT provisioning* under
**Admin → Security → SSO**, or invite the user manually with an email matching
the assertion.

## Checking service status

If the whole team fails at once while the IdP side looks healthy, check the
CloudDesk status page and your inbox for incident notices before changing
configuration. SSO incidents are announced and tracked; most single-user
failures are configuration, not outages.

## What support needs from you

When opening a ticket, include: the IdP you use, the exact error text or
screenshot, approximate time (UTC), the affected email addresses, and whether
the failure is all users or a subset.