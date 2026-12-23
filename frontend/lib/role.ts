/**
 * Role ladder (CLAUDE.md §2): viewer 1 < agent 2 < admin 3.
 * Mirrors `backend/app/core/security.py::require_role` — the UI hides what a
 * role cannot do; the backend still returns 403 if a request slips through.
 */
import type { Role } from "./types";

export const ROLE_RANK: Record<Role, number> = { viewer: 1, agent: 2, admin: 3 };

/** True when `user` meets at least `minimum`. `canAct` = agent or admin. */
export function hasRole(user: { role: Role } | null | undefined, minimum: Role): boolean {
  if (!user) return false;
  return ROLE_RANK[user.role] >= ROLE_RANK[minimum];
}

export function canAct(user: { role: Role } | null | undefined): boolean {
  return hasRole(user, "agent");
}

export function isAdmin(user: { role: Role } | null | undefined): boolean {
  return hasRole(user, "admin");
}
