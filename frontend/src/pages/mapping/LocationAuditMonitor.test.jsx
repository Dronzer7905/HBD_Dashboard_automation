import { render, screen, waitFor } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";
import LocationAuditMonitor from "./LocationAuditMonitor";
import api from "../../configs/api";

vi.mock("../../configs/api", () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

describe("LocationAuditMonitor", () => {
  it("renders Zero-NA shield KPIs, India Post PIN totals, and conflict queue", async () => {
    api.get.mockImplementation((url) => {
      if (url === "/location-audit/overview") {
        return Promise.resolve({
          data: {
            status: "success",
            data: {
              canonical_master: {
                total_locations: 368846,
                states_covered: 38,
                cities_covered: 10298,
                cha_backed_areas: 281085,
                with_verified_pincode: 262369,
                india_post_unique_pincodes: 19586,
                india_post_offices: 164902,
              },
              na_shield: {
                source_tables_na_hits: 0,
                listing_master_na_leaks: 0,
              },
              listing_location_funnel: {
                total: 2167279,
                loc_verified_complete: 1650000,
                loc_missing_area_blocked: 140265,
                loc_conflict_blocked: 1200,
                loc_incomplete_blocked: 375814,
              },
              cha_live_health: {
                total_pages: 247787,
                pincode_master_rows: 164902,
                pages_missing_area_id: 0,
                random_hex_slugs: 0,
              },
            },
          },
        });
      }
      return Promise.resolve({
        data: {
          status: "success",
          data: {
            items: [
              {
                issue_id: 1,
                source_db: "Dashboard",
                source_table: "public.item_data",
                raw_area: "Balicha",
                raw_city: "Udaipur",
                raw_state: "ORISSA",
                raw_pincode: "313001",
                sample_listing_name: "7 Star Orchestra",
                record_count: 7227,
                mismatch_type: "CITY_STATE_MISMATCH",
                suggested_state: "Rajasthan",
                suggested_city: "Udaipur",
                suggested_area: "Balicha",
                suggested_pincode: "313001",
                resolution_status: "PENDING_REVIEW",
              },
            ],
            pagination: { page: 1, total_pages: 1, total: 1 },
          },
        },
      });
    });

    render(<LocationAuditMonitor />);

    await waitFor(() => {
      expect(screen.getByText(/368,846/i)).toBeTruthy();
      expect(screen.getByText(/19,586 PINs/i)).toBeTruthy();
      expect(screen.getByText(/0 leaks/i)).toBeTruthy();
      expect(screen.getByText(/Balicha \/ Udaipur \/ ORISSA/i)).toBeTruthy();
    });
  });
});
