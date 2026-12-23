"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { NAV_ITEMS } from "./nav";
import { cn } from "@/lib/cn";

export function Sidebar() {
  const pathname = usePathname();
  return (
    <nav aria-label="Console" className="flex w-56 shrink-0 flex-col gap-1 border-r border-line bg-white px-3 py-4">
      <Link href="/dashboard" className="mb-4 px-2 text-lg font-bold text-ink">
        CloudDesk
        <span className="block text-xs font-medium text-slate-500">Support console</span>
      </Link>
      {NAV_ITEMS.map((item) => {
        const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
        return (
          <Link
            key={item.href}
            href={item.href}
            aria-current={active ? "page" : undefined}
            className={cn(
              "rounded-md px-2 py-2 text-sm font-medium",
              active ? "bg-accentSoft text-accent" : "text-slate-700 hover:bg-slate-100",
            )}
          >
            {item.label}
          </Link>
        );
      })}
    </nav>
  );
}
