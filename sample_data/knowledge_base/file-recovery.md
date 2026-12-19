---
title: "File Recovery, Trash and Version History"
category: "other"
tags: ["files", "recovery", "trash", "version history", "deleted files", "restore"]
summary: "How to recover deleted files and folders, how long trash retains items, and how version history restores earlier copies."
---

# File Recovery, Trash and Version History

## Where deleted files go

Deleting a file or folder moves it to **Trash**, retained for 30 days. Folder
deletes move the whole tree. After 30 days, or after *Empty trash*, items are
permanently deleted and cannot be restored by the user.

Owners and admins can restore from Trash: **Drive → Trash → select → Restore**.
Restore puts items back at their original path; a name collision creates a
copy beside the existing file.

## Version history

Every edit retains previous versions. **File → Version history** lists them
with author and time; any version can be previewed and restored. Restoring a
version creates a new current version — nothing is lost.

Version history retention is configurable per workspace (30/90/365 days or
unlimited) under **Admin → Workspace → Storage**.

## "The folder disappeared" checklist

When a folder is missing from the file list:

1. **Trash** — the most common cause; check first, including subfolders.
2. **Permissions** — the folder may still exist but be hidden from your role
   (see the workspace roles article). Ask a colleague who had access.
3. **Moved, not deleted** — check *Recent* and search by name; a reorg may have
   moved it.
4. **Shared links** — an old share link can still open the folder even when it
   is hidden from listings; a link found in chat or mail is a recovery path.

## Permanent recovery

Support can recover permanently deleted items from server-side snapshots for a
limited window (typically 7 days) on paid plans. Open a ticket immediately with
the workspace, path, and approximate deletion time — the window is short.