/**
 * Data-fetching hooks. `usePolling` re-runs a loader every `intervalMs`
 * (2 s on the ticket screen, CLAUDE.md §11) and keeps the last good value on
 * `NetworkError` so a dropped connection shows a banner instead of wiping
 * the page. Pure helpers live in `workflowSteps.ts` and are unit-tested.
 */
"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { NetworkError } from "./api";

export interface PollingState<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  networkError: boolean;
  refresh: () => void;
}

export function usePolling<T>(
  loader: () => Promise<T>,
  intervalMs = 2000,
  enabled = true,
): PollingState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [networkError, setNetworkError] = useState(false);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;

  const refresh = useCallback(() => {
    setLoading(true);
    loaderRef.current()
      .then((value) => {
        setData(value);
        setError(null);
        setNetworkError(false);
      })
      .catch((err: unknown) => {
        if (err instanceof NetworkError) {
          setNetworkError(true); // keep `data`: banner, not a blank page
        } else {
          setError(err instanceof Error ? err.message : "Request failed");
        }
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (!enabled) return;
    refresh();
    const id = setInterval(refresh, intervalMs);
    return () => clearInterval(id);
  }, [refresh, intervalMs, enabled]);

  return { data, loading, error, networkError, refresh };
}

/** One-shot fetch (list pages): same error split, no interval. */
export function useFetch<T>(loader: () => Promise<T>, enabled = true): PollingState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [networkError, setNetworkError] = useState(false);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;

  const refresh = useCallback(() => {
    setLoading(true);
    loaderRef.current()
      .then((value) => {
        setData(value);
        setError(null);
        setNetworkError(false);
      })
      .catch((err: unknown) => {
        if (err instanceof NetworkError) setNetworkError(true);
        else setError(err instanceof Error ? err.message : "Request failed");
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (enabled) refresh();
  }, [refresh, enabled]);

  return { data, loading, error, networkError, refresh };
}
