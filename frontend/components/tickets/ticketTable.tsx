"use client";

import Link from "next/link";
import { formatDateTime } from "@/lib/format";
import { CategoryPill, SeverityPill, StatusPill } from "@/components/ui/pill";
import type { TicketSummary } from "@/lib/types";

export function TicketTable({ tickets }: { tickets: TicketSummary[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-line bg-white">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-line bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
            <th scope="col" className="px-4 py-2">Ticket</th>
            <th scope="col" className="px-4 py-2">Customer</th>
            <th scope="col" className="px-4 py-2">Status</th>
            <th scope="col" className="px-4 py-2">Severity</th>
            <th scope="col" className="px-4 py-2">Category</th>
            <th scope="col" className="px-4 py-2">Updated</th>
          </tr>
        </thead>
        <tbody>
          {tickets.map((ticket) => (
            <tr key={ticket.id} className="border-b border-line last:border-0 hover:bg-slate-50">
              <td className="px-4 py-2">
                <Link href={`/tickets/${ticket.id}`} className="font-medium text-accent hover:underline">
                  {ticket.ticket_number}
                </Link>{" "}
                <span className="text-slate-600">{ticket.subject}</span>
                {ticket.escalation_required && (
                  <span className="ml-2 rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-800">Escalation required</span>
                )}
              </td>
              <td className="px-4 py-2">{ticket.customer_name}</td>
              <td className="px-4 py-2"><StatusPill status={ticket.status} /></td>
              <td className="px-4 py-2"><SeverityPill severity={ticket.severity} /></td>
              <td className="px-4 py-2"><CategoryPill category={ticket.category} /></td>
              <td className="px-4 py-2 text-slate-500">{formatDateTime(ticket.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
