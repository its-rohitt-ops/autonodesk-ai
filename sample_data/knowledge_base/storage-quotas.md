---
title: "Storage Quotas and Usage"
category: "storage_quota"
tags: ["storage", "quota", "upload", "disk space", "versions", "attachments"]
summary: "How CloudDesk counts storage toward your quota, why uploads can fail while the dashboard looks fine, and how to free space."
---

# Storage Quotas and Usage

## What counts toward quota

Storage usage includes, per workspace:

- Files and folders in the drive (current version).
- **Version history**: every retained previous version of a file counts its
  full size.
- Email and chat **attachments**, retained for the message lifetime.
- Trash items, for 30 days after deletion; permanent deletion frees the space
  immediately.

This is the most common reason a quota error appears while the dashboard's
usage bar still looks low: the bar shows *current files only*, while the quota
check counts everything above including versions and trash.

## Quota errors on upload

An upload fails with a quota error when adding the file would exceed the
workspace quota. Check the true usage under **Admin → Workspace → Storage**,
which breaks the total into files, versions, attachments, and trash. The
dashboard's simple bar is an estimate refreshed hourly; the admin view is live.

## Freeing space

1. **Prune version history.** Old versions of large files are usually the
   biggest hidden cost. Retention policy can be set per workspace (30/90/365
   days or unlimited).
2. **Empty trash.** Admins can empty the workspace trash directly.
3. **Delete unused attachments** on large message threads.

## Quota by plan

| Plan | Workspace quota |
|---|---|
| Free | 5 GB |
| Pro | 50 GB |
| Business | 250 GB |
| Enterprise | Negotiated (typically 1 TB+) |

Exceeding the quota blocks uploads but never deletes data; existing files stay
readable and downloadable. Quota raises are available on every paid plan and
take effect immediately.