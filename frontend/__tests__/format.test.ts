import { describe, expect, it } from "vitest";
import { formatCost, formatDate, formatDateTime, formatDurationMs, formatNumber, formatPercent, humanize } from "../lib/format";

describe("format", () => {
  it("formats date-time as '19 Dec 2026, 09:00 UTC'", () => {
    expect(formatDateTime("2026-12-19T09:00:00Z")).toBe("19 Dec 2026, 09:00 UTC");
    expect(formatDate("2026-12-19T09:00:00Z")).toBe("19 Dec 2026");
  });

  it("returns an em dash for missing values", () => {
    expect(formatDateTime(null)).toBe("—");
    expect(formatDate(undefined)).toBe("—");
    expect(formatNumber(undefined)).toBe("—");
    expect(formatCost(null)).toBe("—");
    expect(formatDurationMs(undefined)).toBe("—");
    expect(formatPercent(null)).toBe("—");
  });

  it("humanizes snake_case enums", () => {
    expect(humanize("waiting_on_approval")).toBe("Waiting On Approval");
    expect(humanize("critical")).toBe("Critical");
    expect(humanize(null)).toBe("—");
  });

  it("formats numbers, costs, durations and percents", () => {
    expect(formatNumber(1234)).toBe("1,234");
    expect(formatNumber(1234.5, 2)).toBe("1,234.50");
    expect(formatCost(0.1234)).toBe("$0.12");
    expect(formatDurationMs(4500)).toBe("4.5s");
    expect(formatDurationMs(250)).toBe("250ms");
    expect(formatPercent(0.86)).toBe("86%");
  });
});
