---
title: "External Sharing and Guest Access"
category: "workspace_permissions"
tags: ["sharing", "external", "guest", "contractors", "permissions", "policy"]
summary: "How to share workspace folders with external people, which plan settings control it, and why the share dialog can reject guest emails."
---

# External Sharing and Guest Access

## Sharing with people outside your workspace

Any paid plan can share a folder with external collaborators as **guests**.
Guests see only the shared folder, cannot see the member list, and are counted
as viewers, not billable seats.

To share: open the folder, choose **Share → Invite by email**, and enter the
guest address. The guest accepts an invitation and the folder appears in their
**Shared with me** list.

## "External sharing is disabled" errors

The share dialog rejects external addresses when a policy blocks it. Policies,
most restrictive first:

1. **Workspace policy**: **Admin → Workspace → Sharing → External sharing** set
   to *Owners only*, *Admins and owners*, or *Disabled*.
2. **Domain allowlist**: when enabled, only listed domains can receive
   external shares.
3. **Plan level**: free plans cannot share externally at all.

An admin can change the workspace policy; check all three before assuming the
plan is the problem.

## Guest lifecycle and security

- Guests can be revoked instantly under **Admin → Members → Guests**; access
  ends on their next request.
- Guests cannot re-share without explicit permission (*Allow guests to re-share*
  is off by default).
- Every external share is listed in the workspace audit log.

For healthcare, legal, and finance customers, we recommend keeping external
sharing restricted to named domains and reviewing the guest list monthly.