import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CategoryCoverageTabs from "./CategoryCoverageTabs";
import api from "../../configs/api";

vi.mock("../../configs/api", () => ({
  default: { get: vi.fn() },
}));

const PRODUCT_RESPONSE = {
  data: {
    status: "success",
    data: {
      summary: {
        total_products: 1812222,
        mapped_products: 1810804,
        unmapped_products: 1418,
        cha_mapped_products: 289471,
        coverage_percent: 99.92,
        cha_coverage_percent: 15.97,
        total_categories: 4898,
      },
      unmapped_by_marketplace: [
        { marketplace_name: "Blinkit", product_count: 633 },
        { marketplace_name: "IndiaMART", product_count: 432 },
      ],
      items: [
        {
          category_id: 24424,
          marketplace_name: "Amazon",
          category_path: "Grocery > Snack Foods",
          category_level: 2,
          cha_product_category_id: 24424,
          cha_product_category_name: "Snack Foods",
          product_count: 28669,
          status: "CHA_MAPPED",
        },
      ],
      pagination: { page: 1, limit: 50, total: 1, total_pages: 1 },
    },
  },
};

const LISTING_RESPONSE = {
  data: {
    status: "success",
    data: {
      summary: {
        total_listings: 2632511,
        with_raw_category: 2175158,
        unmapped_listings: 457353,
        cha_mapped_listings: 1813969,
        coverage_percent: 82.63,
        cha_coverage_percent: 68.91,
        total_categories: 2530,
      },
      items: [
        {
          raw_category: "['Pharmacy']",
          sub_category: "",
          cleaned_category_name: "Pharmacy",
          cha_category_id: 1362,
          cha_category_name: "Pharmacy",
          listing_count: 122921,
          status: "CHA_MAPPED",
        },
      ],
      pagination: { page: 1, limit: 50, total: 1, total_pages: 1 },
    },
  },
};

describe("CategoryCoverageTabs", () => {
  beforeEach(() => {
    api.get.mockImplementation((url) => {
      if (url === "/category-coverage/products") {
        return Promise.resolve(PRODUCT_RESPONSE);
      }
      if (url === "/category-coverage/listings") {
        return Promise.resolve(LISTING_RESPONSE);
      }
      return Promise.reject(new Error(`Unexpected URL: ${url}`));
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("renders product category summary and rows on initial load", async () => {
    render(<CategoryCoverageTabs />);

    expect(await screen.findByText((1812222).toLocaleString())).toBeTruthy();
    expect(screen.getByText((1418).toLocaleString())).toBeTruthy();
    expect(screen.getByText("Grocery > Snack Foods")).toBeTruthy();
    expect(screen.getByText((28669).toLocaleString())).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith(
      "/category-coverage/products",
      expect.objectContaining({
        params: expect.objectContaining({ page: 1, marketplace: "all", status: "all" }),
      }),
    );
  });

  it("switches to Listing Category Counts tab and loads listings", async () => {
    render(<CategoryCoverageTabs />);
    await screen.findByText("Grocery > Snack Foods");

    fireEvent.click(screen.getByRole("tab", { name: "Listing Category Counts" }));

    expect(await screen.findByText((2632511).toLocaleString())).toBeTruthy();
    expect(screen.getByText((457353).toLocaleString())).toBeTruthy();
    expect(screen.getByText((122921).toLocaleString())).toBeTruthy();
    expect(api.get).toHaveBeenCalledWith(
      "/category-coverage/listings",
      expect.objectContaining({
        params: expect.objectContaining({ group_by: "category", status: "all" }),
      }),
    );
  });

  it("applies unmapped filter when Filter unmapped only is clicked", async () => {
    render(<CategoryCoverageTabs />);
    await screen.findByText((1418).toLocaleString());

    fireEvent.click(screen.getByRole("button", { name: "Filter unmapped only" }));

    await waitFor(() => {
      expect(api.get).toHaveBeenLastCalledWith(
        "/category-coverage/products",
        expect.objectContaining({
          params: expect.objectContaining({ status: "unmapped" }),
        }),
      );
    });
  });
});
