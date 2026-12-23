"use client";

import { useRouter } from "next/navigation";
import { clearSession, storedUser } from "@/lib/api";
import { humanize } from "@/lib/format";

export function TopHeader() {
  const router = useRouter();
  const user = storedUser();
  return (
    <header className="flex items-center justify-between border-b border-line bg-white px-6 py-3">
      <p className="text-sm text-slate-500">
        Signed in as <span className="font-medium text-ink">{user?.full_name ?? user?.email ?? "—"}</span>
        {user && (
          <span className="ml-2 rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
            {humanize(user.role)}
          </span>
        )}
      </p>
      <button
        type="button"
        onClick={() => {
          clearSession();
          router.push("/login");
        }}
        className="text-sm font-medium text-accent hover:underline"
      >
        Sign out
      </button>
    </header>
  );
}
