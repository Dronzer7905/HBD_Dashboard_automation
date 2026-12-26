import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import ScraperScheduler from "./ScraperScheduler";
import api from "../../configs/api";

vi.mock("../../configs/api", () => ({ default: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
const names = ["Amazon", "Blinkit", "Zepto", "DMart", "BigBasket", "Flipkart", "IndiaMART", "JioMart"];
const snapshot = (enabled = true) => ({
  enabled, max_parallel: 1, dispatcher_heartbeat: null,
  scrapers: names.map((name) => ({ id: name.toLowerCase(), name,
    schedule: { enabled: false, time: "02:00", days: [0, 1, 2, 3, 4, 5, 6], arguments: { search_term: "tea", pages: 1 }, revision: 0 },
    next_run: null, readiness: { ready: true }, active_run: null, last_run: null, history: [],
    fields: { search_term: "text", pages: "pages" }, required: ["search_term"],
  })),
});
beforeEach(() => {
  api.get.mockResolvedValue({ data: snapshot() });
  api.post.mockResolvedValue({ data: { publication_confirmed: true } });
  api.put.mockResolvedValue({ data: {} });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });
const amazon = () => screen.getByRole("heading", { name: "Amazon" }).closest("article");

describe("Commerce scraper admin controls", () => {
  it("renders all eight disabled schedules using live status, with no deferred workloads", async () => {
    render(<ScraperScheduler />);
    await screen.findByRole("heading", { name: "Amazon" });
    for (const name of names) expect(screen.getByRole("heading", { name })).toBeTruthy();
    expect(screen.queryByText("Local News")).toBeNull();
    expect(screen.queryByText("Zomato Menus")).toBeNull();
    expect(within(amazon()).getByText("disabled")).toBeTruthy();
  });

  it("disables execution when deployment collection is off", async () => {
    api.get.mockResolvedValue({ data: snapshot(false) });
    render(<ScraperScheduler />);
    await screen.findByText(/Live collection is disabled/);
    expect(within(amazon()).getByRole("button", { name: "Run now" }).disabled).toBe(true);
    fireEvent.click(within(amazon()).getByText(/Schedule and collection settings/));
    expect(within(amazon()).getByRole("checkbox", { name: "Enable schedule" }).disabled).toBe(true);
    expect(screen.getByRole("button", { name: "Pause all schedules" }).disabled).toBe(false);
  });

  it("queues one run with the edited collection settings and retains unsaved schedule edits", async () => {
    render(<ScraperScheduler />);
    await screen.findByRole("heading", { name: "Amazon" });
    const card = amazon();
    fireEvent.click(within(card).getByText(/Schedule and collection settings/));
    fireEvent.change(within(card).getByLabelText(/Search term/), { target: { value: "coffee" } });
    fireEvent.click(within(card).getByRole("button", { name: "Run now" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/commerce/scrapers/amazon/run", { arguments: { search_term: "coffee", pages: 1 } }));
    await screen.findByText("Scraper controls updated.");
    expect(within(card).getByLabelText(/Search term/).value).toBe("coffee");
  });

  it("keeps pause scheduling distinct from stopping a running collector", async () => {
    const data = snapshot();
    data.scrapers[0].schedule.enabled = true;
    data.scrapers[0].active_run = { run_id: "run-one", status: "RUNNING", created_at: "2026-12-06T04:00:00Z",
      phase: "Search page 1/2", progress: 40, counts: { inserted: 10, updated: 2, rejected: 0 }, stop_requested: false };
    api.get.mockResolvedValue({ data });
    render(<ScraperScheduler />);
    await screen.findByText("Search page 1/2");
    const card = amazon();
    fireEvent.click(within(card).getByRole("button", { name: "Pause schedule" }));
    await waitFor(() => expect(api.put).toHaveBeenCalledWith("/commerce/scrapers/amazon/schedule", expect.objectContaining({ enabled: false })));
    expect(api.post).not.toHaveBeenCalled();
    await waitFor(() => expect(within(card).getByRole("button", { name: "Stop current run" }).disabled).toBe(false));
    fireEvent.click(within(card).getByRole("button", { name: "Stop current run" }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith("/commerce/scrapers/amazon/stop", {}));
  });

  it("shows backend failures instead of pretending a queued run succeeded", async () => {
    api.post.mockRejectedValue({ response: { data: { message: "Source table requires verification" } } });
    render(<ScraperScheduler />);
    await screen.findByRole("heading", { name: "Amazon" });
    fireEvent.click(within(amazon()).getByRole("button", { name: "Run now" }));
    await screen.findByText("Source table requires verification");
    expect(screen.queryByText("Scraper controls updated.")).toBeNull();
  });
});
