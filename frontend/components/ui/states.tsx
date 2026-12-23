import type { ReactNode } from "react";

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return <p className="py-8 text-center text-sm text-slate-500">{label}</p>;
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800">
      <p>{message}</p>
      {onRetry && (
        <button type="button" onClick={onRetry} className="mt-2 font-medium underline">
          Try again
        </button>
      )}
    </div>
  );
}

export function EmptyState({
  title = "Nothing here yet",
  children,
}: {
  title?: string;
  children?: ReactNode;
}) {
  return (
    <div data-testid="empty-state" className="rounded-lg border border-dashed border-slate-300 bg-white px-4 py-10 text-center">
      <p className="font-medium text-slate-700">{title}</p>
      {children && <p className="mt-1 text-sm text-slate-500">{children}</p>}
    </div>
  );
}

export function NetworkBanner({ onRetry }: { onRetry?: () => void }) {
  return (
    <div role="alert" className="mb-4 rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <span className="font-medium">Connection lost.</span> Showing the last data we received.
      {onRetry && (
        <button type="button" onClick={onRetry} className="ml-2 font-medium underline">
          Retry now
        </button>
      )}
    </div>
  );
}

/** Honest placeholder for a backend route that does not exist yet. */
export function EndpointPendingState({ endpoint }: { endpoint: string }) {
  return (
    <EmptyState title="This page is waiting on its backend route">
      <span className="block">
        <code className="font-mono">{endpoint}</code> is defined in docs/API_CONTRACT.md but has no
        router yet (P13 backend backfill). The page is typed and ready — it will populate as soon as
        the route lands.
      </span>
    </EmptyState>
  );
}
