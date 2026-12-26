import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SyncControlCenter from "./SyncControlCenter";
import api from "../../configs/api";

vi.mock("../../configs/api", () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

const BASE_OVERVIEW = {
  status: "success",
  data: {
    cha_database_online: true,
    cha_total_pages: 247000,
    cha_total_catalog_items: 2000,
    cha_total_affiliate_products: 0,
    zero_affiliate_warning: true,
    cha_existing_pages_mirrored: 247000,
    sync_ready_unsynced_listings: 239291,
    unsynced_ready_bridged_products: 897881,
    total_tracked: 417,
    total_tracked_products: 3944,
    synced_affiliate_products: 0,
    staged_pages_count: 10000,
    locked_by_user_edits: 0,
    dead_letter_error_count: 0,
    cha_target: {
      target_label: "LIVE (10.0.0.5:5432/cityhangaround)",
      env_tier: "LIVE",
      preflight_passed: false,
      repair_required: true,
      blocking_reasons: ["Target CHA missing location_migration_map links (cities=2, areas=15)"],
      warnings: ["Target CHA currently has 0 affiliate_products"],
      location_gaps: { cities_missing_loc_map: 2, areas_missing_loc_map: 15 },
      bridge_and_category_gaps: { missing_bridge_pairs: 4 },
      tracking_drift: { stale_synced_affiliate_products: 1001 },
    },
  },
};

function mockGets(overviewPayload = BASE_OVERVIEW) {
  api.get.mockImplementation((url) => {
    if (url.startsWith("/sync-control/overview")) return Promise.resolve({ data: overviewPayload });
    if (url.startsWith("/sync-control/jobs")) return Promise.resolve({ data: { status: "success", data: { items: [] } } });
    if (url.startsWith("/sync-control/staged") || url.startsWith("/sync-control/tracked-products")) {
      return Promise.resolve({ data: { status: "success", data: { items: [], total: 0 } } });
    }
    if (url.startsWith("/sync-control/affiliate-status")) {
      return Promise.resolve({ data: { status: "success", data: { converted_offers: 1602485, total_sent_tracked: 0, recent_batches: [] } } });
    }
    return Promise.resolve({ data: { status: "success", data: [] } });
  });
}

describe("SyncControlCenter live preflight and 3-lane launcher", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    cleanup();
  });

  it("blocks click-to-sync buttons until preflight passes and unlocks after passing", async () => {
    mockGets();
    render(
      <MemoryRouter>
        <SyncControlCenter />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText(/LIVE \(10\.0\.0\.5:5432\/cityhangaround\)/i)).toBeTruthy();
    });

    const syncListingsBtn = screen.getByRole("button", { name: /Sync Listings/i });
    const syncCatalogBtn = screen.getByRole("button", { name: /Sync Catalog/i });
    const syncAffBtn = screen.getByRole("button", { name: /Sync Affiliates/i });

    expect(syncListingsBtn.disabled).toBe(true);
    expect(syncCatalogBtn.disabled).toBe(true);
    expect(syncAffBtn.disabled).toBe(true);

    api.post.mockResolvedValueOnce({
      data: {
        status: "success",
        data: {
          target: BASE_OVERVIEW.data.cha_target,
          preflight_passed: true,
          blocking_reasons: [],
          warnings: [],
          location_gaps: {},
          bridge_and_category_gaps: {},
          tracking_drift: {},
        },
      },
    });

    fireEvent.click(screen.getByRole("button", { name: /1\. Check Target CHA/i }));

    await waitFor(() => {
      expect(syncListingsBtn.disabled).toBe(false);
      expect(syncCatalogBtn.disabled).toBe(false);
      expect(syncAffBtn.disabled).toBe(false);
    });
  });

  it("requires APPROVE_SYNC_BATCH and posts job_type=LISTINGS when starting listings sync", async () => {
    const passedOverview = {
      ...BASE_OVERVIEW,
      data: {
        ...BASE_OVERVIEW.data,
        cha_target: { ...BASE_OVERVIEW.data.cha_target, preflight_passed: true, repair_required: false, blocking_reasons: [] },
      },
    };
    mockGets(passedOverview);

    render(
      <MemoryRouter>
        <SyncControlCenter />
      </MemoryRouter>
    );

    const syncListingsBtn = await screen.findByRole("button", { name: /Sync Listings/i });
    await waitFor(() => expect(syncListingsBtn.disabled).toBe(false));
    fireEvent.click(syncListingsBtn);

    const input = await screen.findByPlaceholderText("APPROVE_SYNC_BATCH");
    fireEvent.change(input, { target: { value: "APPROVE_SYNC_BATCH" } });

    api.post.mockResolvedValueOnce({
      data: { status: "success", message: "Started LISTINGS sync job", data: { job_id: "j1" } },
    });

    fireEvent.click(screen.getByRole("button", { name: /Authorize & Start Job/i }));

    await waitFor(() => {
      expect(api.post).toHaveBeenCalledWith(
        "/sync-control/jobs/start",
        expect.objectContaining({
          job_type: "LISTINGS",
          limit: 200,
          confirm_text: "APPROVE_SYNC_BATCH",
        })
      );
    });
  });
});
