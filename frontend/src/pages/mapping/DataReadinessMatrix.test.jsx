import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import DataReadinessMatrix from "./DataReadinessMatrix";
import api from "../../configs/api";

vi.mock("../../configs/api", () => ({
  default: { get: vi.fn() },
}));

const OVERVIEW_MOCK = {
  data: {
    status: "success",
    data: {
      sync_to_cha_executed: false,
      listing_summary: {
        raw_combined: 4782274,
        canonical_listing_master: 2250000,
        duplicates_collapsed: 2532274,
        master_clean_contacts: 1216000,
        master_missing_contacts: 1034000,
        sync_ready_full: 1100000,
        cha_category_mapped: 1950000,
        pool_master_only: 1000000,
        pool_item_only: 1000000,
        pool_both_enriched: 250000,
      },
      listing_matrix_cells: [
        { contact_segment: "CLEAN_FULL_CONTACT", category_status: "CHA_MAPPED", readiness_status: "SYNC_READY_FULL", count: 1100000 },
        { contact_segment: "ADDR_ONLY_MISSING_PHONE", category_status: "CHA_MAPPED", readiness_status: "ENRICH_CONTACTS_NEEDED", count: 650000 },
      ],
      product_summary: {
        total_products: 1812222,
        clean_complete: 1770000,
        missing_image_only: 34559,
        cha_category_mapped: 1791468,
        affiliate_converted: 1602485,
        sync_ready_full: 1750000,
      },
      product_marketplace_matrix: [
        {
          marketplace_name: "Amazon",
          total: 1602485,
          clean_complete: 1600257,
          missing_image: 0,
          missing_price_or_data: 2228,
          cha_mapped: 1590509,
          affiliate_converted: 1602485,
          sync_ready_full: 1588000,
        },
      ],
    },
  },
};

const LISTINGS_MOCK = {
  data: {
    status: "success",
    data: {
      pool: "clean",
      items: [
        {
          master_listing_id: 1,
          business_name: "Gupta Kirana",
          cleaned_phone: "9876543210",
          cleaned_address: "12 MG Road",
          city: "Mumbai",
          state: "Maharashtra",
          cleaned_category: "Kirana",
          cha_category_name: "Supermarkets",
          source_pools: "both",
          merged_row_count: 2,
          contact_segment: "CLEAN_FULL_CONTACT",
          readiness_status: "SYNC_READY_FULL",
        },
      ],
      pagination: { page: 1, limit: 25, total: 1, total_pages: 1 },
    },
  },
};

describe("DataReadinessMatrix", () => {
  beforeEach(() => {
    api.get.mockImplementation((url) => {
      if (url === "/readiness-matrix/overview") return Promise.resolve(OVERVIEW_MOCK);
      if (url === "/readiness-matrix/listings") return Promise.resolve(LISTINGS_MOCK);
      if (url === "/readiness-matrix/products") {
        return Promise.resolve({ data: { status: "success", data: { items: [], pagination: { page: 1, total_pages: 1, total: 0 } } } });
      }
      return Promise.resolve({ data: { status: "success", data: { unmapped_listing_categories: [], unmapped_product_categories: [] } } });
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders local-only notice, KPI funnel, and dual matrices on load", async () => {
    render(<DataReadinessMatrix />);
    await waitFor(() => {
      expect(screen.getByText(/LOCAL PREPARATION MATRIX ONLY/i)).toBeTruthy();
      expect(screen.getByText("2,250,000")).toBeTruthy();
      expect(screen.getByText("Amazon")).toBeTruthy();
    });
  });

  it("drills down into Listing Master tab when clicking a matrix count", async () => {
    render(<DataReadinessMatrix />);
    await waitFor(() => expect(screen.getAllByText("1,100,000").length).toBeGreaterThan(0));

    fireEvent.click(screen.getAllByText("1,100,000")[0]);
    await waitFor(() => {
      expect(screen.getByText("Gupta Kirana")).toBeTruthy();
    });
  });
});
