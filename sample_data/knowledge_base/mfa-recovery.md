---
title: "MFA Recovery"
category: "login_issue"
tags: ["mfa", "two-factor", "lockout", "backup codes", "account recovery"]
summary: "How MFA lockout works, how to unlock an account, and how to recover access with backup codes or an ownership review."
---

# MFA Recovery

## MFA lockout policy

After 5 consecutive failed MFA attempts, CloudDesk locks the account for
security. The lockout lasts 30 minutes and resets automatically. A lockout does
not delete data or revoke API keys; it only blocks new sign-ins.

If you lock yourself out repeatedly, wait the full 30 minutes before the next
attempt — attempting during a lockout extends nothing, it just fails.

## Using backup codes

Each account gets 10 backup codes when MFA is first enabled. Every code works
once. On the MFA prompt, choose **Use a backup code** and enter any unused code.
Codes are shown only once, at enrolment; CloudDesk cannot show them again.

If you had stored the codes in a shared document or password manager, search
there. A code found later still works as long as it was not consumed.

## No backup codes and no authenticator

Access recovery requires an ownership review:

1. A workspace admin contacts support from the account's primary email.
2. Support verifies the request against billing contact and recent activity.
3. On approval, MFA is disabled for one sign-in; you enrol a new factor
   immediately and 10 fresh backup codes are issued.

Recovery takes up to one business day. We never bypass MFA on a first contact
by chat, and we never send new backup codes to a different email than the one
on the account.

## Preventing repeat lockouts

- Sync your authenticator clock: TOTP codes fail when the device clock drifts.
- Keep at least two backup codes outside the machine you authenticate from.
- Workspace admins can see which members have MFA enabled under
  **Admin → Members → Security**, and remind anyone without it.