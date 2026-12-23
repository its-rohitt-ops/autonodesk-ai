import { describe, expect, it } from "vitest";
import { canAct, hasRole, isAdmin } from "../lib/role";

describe("role ladder", () => {
  it("enforces viewer < agent < admin", () => {
    expect(hasRole({ role: "viewer" }, "viewer")).toBe(true);
    expect(hasRole({ role: "viewer" }, "agent")).toBe(false);
    expect(hasRole({ role: "agent" }, "admin")).toBe(false);
    expect(hasRole({ role: "admin" }, "admin")).toBe(true);
    expect(hasRole(null, "viewer")).toBe(false);
    expect(hasRole(undefined, "viewer")).toBe(false);
  });

  it("canAct is agent or admin; isAdmin is admin only", () => {
    expect(canAct({ role: "viewer" })).toBe(false);
    expect(canAct({ role: "agent" })).toBe(true);
    expect(canAct({ role: "admin" })).toBe(true);
    expect(isAdmin({ role: "agent" })).toBe(false);
    expect(isAdmin({ role: "admin" })).toBe(true);
  });
});
