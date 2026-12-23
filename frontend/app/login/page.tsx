"use client";

/**
 * P12-3 — demo login. Picks one of the three demo profiles in
 * `backend/app/api/auth.py` (`_DEMO_PROFILES`); `POST /auth/demo-login`
 * returns the JWT, which `api.saveSession` stores for the typed client.
 * No passwords in v1: the backend only issues demo tokens (DEMO_MODE).
 */
import { Suspense, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api, saveSession } from "@/lib/api";
import type { Role } from "@/lib/types";

const DEMO_PROFILES: Array<{ email: string; role: Role; label: string; note: string }> = [
  { email: "admin@clouddesk.demo", role: "admin", label: "Ada Admin", note: "Everything + reindex" },
  { email: "sam.agent@clouddesk.demo", role: "agent", label: "Sam Agent", note: "Run, reply, approve" },
  { email: "vic.viewer@clouddesk.demo", role: "viewer", label: "Vic Viewer", note: "Read-only" },
];

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [email, setEmail] = useState(DEMO_PROFILES[1].email);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await api.demoLogin({ email });
      saveSession(response);
      router.push("/dashboard");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex max-w-md flex-col items-center px-6 py-24">
      <h1 className="text-2xl font-bold">Sign in to CloudDesk</h1>
      <p className="mt-2 text-center text-sm text-slate-600">
        Demo mode: pick a demo profile. No password — the backend issues a token for the
        selected demo user.
      </p>
      {params.get("reason") === "expired" && (
        <p role="alert" className="mt-4 w-full rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 ring-1 ring-amber-200">
          Your session expired. Please sign in again.
        </p>
      )}
      {error && (
        <p role="alert" className="mt-4 w-full rounded-md bg-red-50 px-3 py-2 text-sm text-red-800 ring-1 ring-red-200">
          {error}
        </p>
      )}
      <form onSubmit={submit} className="mt-6 w-full space-y-3">
        <label htmlFor="demo-email" className="block text-sm font-medium">
          Demo profile
        </label>
        <select
          id="demo-email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          className="w-full rounded-md border border-slate-300 bg-white px-3 py-2"
        >
          {DEMO_PROFILES.map((profile) => (
            <option key={profile.email} value={profile.email}>
              {profile.label} — {profile.email} ({profile.role}: {profile.note})
            </option>
          ))}
        </select>
        <button
          type="submit"
          disabled={busy}
          className="w-full rounded-md bg-blue-700 px-4 py-2 font-medium text-white disabled:bg-slate-300"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}

export default function LoginPage() {
  return (
    <Suspense fallback={<p className="py-24 text-center text-sm text-slate-500">Loading…</p>}>
      <LoginForm />
    </Suspense>
  );
}
