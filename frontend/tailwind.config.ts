import type { Config } from "tailwindcss";

/**
 * CloudDesk console theme (CLAUDE.md §11): hand-written kit, no UI library,
 * no gradients. Plain, high-contrast surfaces so status pills and severities
 * read at a glance for support agents.
 */
const config: Config = {
  content: [
    "./app/**/*.{ts,tsx}",
    "./components/**/*.{ts,tsx}",
    "./lib/**/*.{ts,tsx}",
  ],
  theme: {
    extend: {
      colors: {
        ink: "#17233b",
        paper: "#f8fafc",
        line: "#d9e1ec",
        accent: "#1d4ed8",
        accentSoft: "#dbeafe",
        ok: "#15803d",
        warn: "#b45309",
        bad: "#b91c1c",
      },
    },
  },
  plugins: [],
};

export default config;
