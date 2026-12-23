"use client";

/** P12-4 — read-only customer list. `GET /api/v1/customers`. */
import { useState } from "react";
import Link from "next/link";
import { api } from "@/lib/api";
import { useFetch } from "@/lib/hooks";
import { PageHeader } from "@/components/ui/card";
import { EmptyState, ErrorState, LoadingState, NetworkBanner } from "@/components/ui/states";
import { formatDate, formatNumber, humanize } from "@/lib/format";

export default function CustomersPage() {
  const [search, setSearch] = useState("");
  const { data, loading, error, networkError, refresh } = useFetch(() =>
    api.listCustomers({ search: search || undefined, page_size: 25 }),
  );

  if (loading) return <LoadingState label="Loading customers…" />;
  if (error && !data) return <ErrorState message={error} onRetry={refresh} />;

  return (
    <div>
      <PageHeader title="Customers" subtitle="Search by name, email or company." />
      {networkError && <NetworkBanner onRetry={refresh} />}
      <form
        className="mb-4 flex gap-2"
        onSubmit={(e) => { e.preventDefault(); refresh(); }}
      >
        <input
          aria-label="Search customers"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search name, email, company…"
          className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm"
        />
        <button type="submit" className="rounded-md bg-blue-700 px-3 py-1.5 text-sm font-medium text-white">Search</button>
      </form>
      {data && data.items.length > 0 ? (
        <div className="overflow-x-auto rounded-lg border border-line bg-white">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-line bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
                <th scope="col" className="px-4 py-2">Customer</th>
                <th scope="col" className="px-4 py-2">Plan</th>
                <th scope="col" className="px-4 py-2">Status</th>
                <th scope="col" className="px-4 py-2">Lifetime value</th>
                <th scope="col" className="px-4 py-2">Since</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((customer) => (
                <tr key={customer.id} className="border-b border-line last:border-0 hover:bg-slate-50">
                  <td className="px-4 py-2">
                    <Link href={`/customers/${customer.id}`} className="font-medium text-accent hover:underline">{customer.name}</Link>{" "}
                    <span className="text-slate-500">{customer.email}</span>
                  </td>
                  <td className="px-4 py-2">{humanize(customer.plan_name)}</td>
                  <td className="px-4 py-2">{humanize(customer.status)}</td>
                  <td className="px-4 py-2">${formatNumber(customer.lifetime_value)}</td>
                  <td className="px-4 py-2 text-slate-500">{formatDate(customer.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState title="No customers found" />
      )}
    </div>
  );
}
