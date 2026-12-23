import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Standalone output for the Phase 13 Docker image (CLAUDE.md §15).
  output: "standalone",
  // Keep the service-role key out of the browser bundle: the frontend only
  // ever reads NEXT_PUBLIC_* values, and those are inlined at build time.
  reactStrictMode: true,
};

export default nextConfig;
