import { describe, expect, it, vi, beforeEach } from "vitest";
import { api, ApiError, NetworkError } from "../lib/api";

function fakeResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    statusText: status === 200 ? "OK" : "Error",
    json: async () => body,
  } as Response;
}

describe("api client", () => {
  beforeEach(() => vi.restoreAllMocks());

  it("requests the tickets list with query params", async () => {
    const fetchMock = vi
      .spyOn(global, "fetch")
      .mockResolvedValue(fakeResponse({ items: [], total: 0, page: 1, page_size: 25 }));
    const page = await api.listTickets({ status: "new", page_size: 25 });
    expect(page.total).toBe(0);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/tickets?status=new&page_size=25"),
      expect.anything(),
    );
  });

  it("throws NetworkError when fetch itself fails", async () => {
    vi.spyOn(global, "fetch").mockRejectedValue(new TypeError("fetch failed"));
    await expect(api.health()).rejects.toBeInstanceOf(NetworkError);
  });

  it("throws ApiError with the backend detail on non-2xx", async () => {
    vi.spyOn(global, "fetch").mockResolvedValue(fakeResponse({ detail: "not found" }, 404));
    await expect(api.getTicket("missing")).rejects.toMatchObject<Partial<ApiError>>({ status: 404 });
  });
});
