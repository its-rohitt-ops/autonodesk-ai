---
title: "Password Reset Guide"
category: "login_issue"
tags: ["password", "reset", "login", "account recovery"]
summary: "How to reset a CloudDesk password, why reset emails can be delayed, and what to do when the reset link does not arrive."
---

# Password Reset Guide

## Resetting your password

From the CloudDesk sign-in page, choose **Forgot password** and enter the email
address of the account. We send a reset link that is valid for 60 minutes and
can be used once. After resetting, every existing session is signed out except
the one that performed the reset.

Reset links are case-sensitive and expire quickly: request a new link rather
than reusing an old email.

## The reset email never arrives

Check these in order:

1. **Spam and junk folders.** Bulk-mail filters often quarantine first-time mail
   from a new sender. Add `mail@clouddesk.example` to your contacts.
2. **Corporate mail filtering.** Some providers hold mail from unknown senders
   for review. Ask your mail administrator whether messages from CloudDesk are
   quarantined for your domain.
3. **Wrong address.** The reset email goes only to the primary address on the
   account. If you previously changed it, confirm the current one from a signed-in
   session under **Account → Email**.

If none of these apply within 15 minutes of requesting the link, contact support
and we will check delivery logs for your address.

## Resetting when MFA is enabled

A password reset does not remove MFA. After resetting the password, you will
still be asked for your second factor. If you cannot provide it, follow the
[MFA recovery](mfa-recovery) article instead.

## Security note

CloudDesk staff will never ask for your password or a one-time code by email,
chat, or phone. If someone does, report it as a security issue immediately.