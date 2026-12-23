"use client";

/**
 * P12-4 — read-only knowledge search. `POST /api/v1/knowledge/search`
 * (hybrid/semantic/keyword). Reindex is admin-only and stays disabled
 * until Phase 14 (backend allows it; the UI gate is `isAdmin`).
 */
import { useState, type FormEvent } from "react";
import { api, storedUser } from "@/lib/api";
import { isAdmin } from "@/lib/role";
import { Card, PageHeader } from "@/components/ui/card";
import { ErrorState, EmptyState, LoadingState } from "@/components/ui/states";
import { Button } from "@/components/ui/button";
import { formatDurationMs, formatPercent } from "@/lib/format";
import type { Evidence, SearchMode } from "@/lib/types";

const MODES: Array<{ value: SearchMode; label: string }> = [
  { value: "hybrid", label: "Hybrid (semantic + keyword)" },
  { value: "semantic", label: "Semantic only" },
  { value: "keyword", label: "Keyword only" },
];

export default function KnowledgePage() {
  const [query, setQuery] = useState("");
  const [mode, setMode] = useState<SearchMode>("hybrid");
  const [results, setResults] = useState<Evidence[] | null>(null);
  const [tookMs, setTookMs] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const response = await api.searchKnowledge({ query: query.trim(), top_k: 5, mode });
      setResults(response.results);
      setTookMs(response.took_ms);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Search failed");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div>
      <PageHeader title="Knowledge base" subtitle="Search the help articles the agents cite as evidence." />
      <form onSubmit={submit} className="mb-4 flex flex-wrap gap-2">
        <input
          aria-label="Search the knowledge base"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="e.g. uploads failing because storage quota is exceeded"
          className="min-w-72 flex-1 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm"
        />
        <select aria-label="Search mode" value={mode} onChange={(e) => setMode(e.target.value as SearchMode)} className="rounded-md border border-slate-300 bg-white px-2 py-2 text-sm">
          {MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select>
        <Button type="submit" variant="primary" disabled={loading || !query.trim()}>
          {loading ? "Searching…" : "Search"}
        </Button>
      </form>
      <Button
        disabled={!isAdmin(storedUser())}
        title={isAdmin(storedUser()) ? "Rebuild the vector index from the articles" : "Reindex is admin-only"}
      >
        Reindex knowledge base
      </Button>

      {error && <div className="mt-4"><ErrorState message={error} /></div>}
      {loading && <LoadingState label="Searching…" />}
      {results && results.length === 0 && !loading && (
        <div className="mt-4"><EmptyState title="No articles matched">Try different keywords.</EmptyState></div>
      )}
      {results && results.length > 0 && (
        <div className="mt-4 space-y-4">
          <p className="text-sm text-slate-500">{results.length} result{results.length === 1 ? "" : "s"} · {formatDurationMs(tookMs)}</p>
          {results.map((result) => (
            <Card key={result.id} title={result.title}>
              <p className="text-sm text-slate-600 whitespace-pre-wrap">{result.snippet}</p>
              <p className="mt-2 text-xs text-slate-500">
                {result.source} · relevance {formatPercent(result.score)}
              </p>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
