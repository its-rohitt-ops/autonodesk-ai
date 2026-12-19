---
title: "Workspace Roles and Permissions"
category: "workspace_permissions"
tags: ["roles", "permissions", "admin", "member", "viewer", "inheritance"]
summary: "The CloudDesk role model — owner, admin, member, viewer — what each can do, and how folder permissions inherit from the workspace."
---

# Workspace Roles and Permissions

## The four roles

| Role | Manage members | Manage billing | Edit files | Share externally |
|---|---|---|---|---|
| Owner | yes | yes | yes | per policy |
| Admin | yes | yes | yes | per policy |
| Member | no | no | yes | per policy |
| Viewer | no | no | no | per policy |

A workspace has exactly one Owner. Owners can promote admins and demote any
role. Member and viewer permissions to individual folders come from folder
shares on top of the base role.

## Why a member cannot see a shared folder

Folder visibility is the intersection of two grants:

1. The member's role must allow reading the folder's parent.
2. The folder must be shared with the member, their team, or *anyone in the
   workspace* — and no inherited policy may block it.

An *inherited policy block* is the common surprise: a workspace-level sharing
or compliance policy can hide folders from roles even when the folder share
exists. Admins can see the effective permission of any user-folder pair under
**Folder → Share → Check access**.

## Teams and groups

Teams bundle members for sharing. Sharing a folder with a team applies to every
current member; new members joining the team inherit access automatically.
Removing someone from the team removes their folder access on their next
request — access is checked live, not cached for long.

## Changing roles safely

- Demotions take effect immediately; the user keeps folders they own or are
  individually shared.
- Before removing an admin, transfer ownership of any workspace they solely own.
- Role changes are recorded in the audit log with actor and timestamp.