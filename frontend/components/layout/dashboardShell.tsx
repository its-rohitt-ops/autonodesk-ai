"use client";

import { useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Sidebar } from "./sidebar";
import { TopHeader } from "./header";
import { storedUser } from "@/lib/api";
import type { User } from "@/lib/types";

/**
 * Client-side route guard + chrome for the `(dashboard)` group (P12-3).
 * Server-side protection stays in the backend (`require_role` → 401/403);
 * this only keeps logged-out browsers out of the shell and shows the role.
 */
export function DashboardShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [user, setUser] = useState<User | null | undefined>(undefined);

  useEffect(() => {
    const found = storedUser();
    setUser(found);
    if (!found) router.replace("/login");
  }, [router]);

  if (user === undefined || user === null) {
    return <p className="py-10 text-center text-sm text-slate-500">Loading…</p>;
  }
  return (
    <div className="flex min-h-screen">
      <Sidebar />
      <div className="min-w-0 flex-1">
        <TopHeader />
        <main className="mx-auto max-w-6xl px-6 py-6">{children}</main>
      </div>
    </div>
  );
}
