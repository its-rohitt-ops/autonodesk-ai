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

  it("unwraps the {events} envelope returned by GET /tickets/{id}/events", async () => {
    vi.spyOn(global, "fetch").mockResolvedValue(
      fakeResponse({ events: [{ id: "e1", event_type: "node_completed" }] }),
    );
    await expect(api.getEvents("CD-1002")).resolves.toEqual([{ id: "e1", event_type: "node_completed" }]);
  });

  it("runs the workflow with an empty POST body", async () => {
    const fetchMock = vi.spyOn(global, "fetch").mockResolvedValue(
      fakeResponse({ workflow_id: "w1", ticket_id: "t1", status: "queued", ticket: {} }, 202),
    );
    await api.runTicket("CD-1002");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/tickets/CD-1002/run"),
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("decides an approval on the approve/reject sub-route with the note", async () => {
    const fetchMock = vi.spyOn(global, "fetch").mockResolvedValue(fakeResponse({ detail: "approved" }));
    await api.decideApproval("ap-1", true, "Refund verified");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/approvals/ap-1/approve"),
      expect.objectContaining({ method: "POST", body: JSON.stringify({ note: "Refund verified" }) }),
    );
  });

  it("rejects an approval on the reject sub-route", async () => {
    const fetchMock = vi.spyOn(global, "fetch").mockResolvedValue(fakeResponse({ detail: "rejected" }));
    await api.decideApproval("ap-1", false);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/approvals/ap-1/reject"),
      expect.objectContaining({ method: "POST" }),
    );
  });

  it("posts a reply with body and internal flag", async () => {
    const fetchMock = vi.spyOn(global, "fetch").mockResolvedValue(fakeResponse({ id: "m1" }, 201));
    await api.reply("CD-1002", "Hello", true);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/tickets/CD-1002/reply"),
      expect.objectContaining({ method: "POST", body: JSON.stringify({ body: "Hello", internal: true }) }),
    );
  });

  it("posts request-info and escalate bodies", async () => {
    const fetchMock = vi.spyOn(global, "fetch").mockResolvedValue(fakeResponse({}, 201));
    await api.requestInfo("CD-1002", ["Which browser?"]);
    await api.escalateTicket("CD-1002", "Possible breach", "urgent");
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/tickets/CD-1002/request-info"),
      expect.objectContaining({ method: "POST", body: JSON.stringify({ questions: ["Which browser?"] }) }),
    );
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/tickets/CD-1002/escalate"),
      expect.objectContaining({ method: "POST", body: JSON.stringify({ reason: "Possible breach", priority: "urgent" }) }),
    );
  });
});
