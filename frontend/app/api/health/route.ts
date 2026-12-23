import { NextResponse } from "next/server";

/**
 * Frontend health probe (CLAUDE.md §11, §15). Proxies the backend's
 * `/health/live` so the frontend container's HEALTHCHECK proves both tiers.
 */
export async function GET() {
  const base = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
  try {
    const response = await fetch(`${base}/health/live`, { cache: "no-store" });
    if (!response.ok) {
      return NextResponse.json({ status: "degraded", backend: response.status }, { status: 503 });
    }
    return NextResponse.json({ status: "ok", backend: "alive" });
  } catch {
    return NextResponse.json({ status: "degraded", backend: "unreachable" }, { status: 503 });
  }
}
