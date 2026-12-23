/**
 * Navigation declared once (CLAUDE.md §11). The sidebar, any future mobile
 * nav and role checks all read from this list — never duplicate hrefs.
 */
export interface NavItem {
  href: string;
  label: string;
  /** Minimum role that should see the item. All items are viewer-readable
   *  in v1 (reads are open); mutating actions are gated by `canAct`. */
  minRole?: "viewer" | "agent" | "admin";
  adminOnly?: boolean;
}

export const NAV_ITEMS: NavItem[] = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/tickets", label: "Tickets" },
  { href: "/customers", label: "Customers" },
  { href: "/knowledge", label: "Knowledge base" },
  { href: "/escalations", label: "Escalations" },
  { href: "/agents", label: "Agents" },
  { href: "/audit", label: "Audit" },
  { href: "/settings", label: "Settings" },
];
