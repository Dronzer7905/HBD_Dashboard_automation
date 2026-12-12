import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import api from "../../utils/Api";
import CleanProductMaster from "./CleanProductMaster";

vi.mock("../../utils/Api", () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));

const product = {
  master_id: 42,
  product_name: "Acme Milk 500 g",
  brand: "Acme",
  size: "500g",
  product_category_id: 7,
  category_path: "Food > Dairy > Milk",
  offer_count: 3,
  representative_reason: "variant_accuracy=3; display_completeness=3",
  representative_offer: {
    title: "Acme Milk 500 g",
    platform: "Amazon",
    price: 4.99,
    image_url: "https://images.example/milk.jpg",
  },
};

const review = {
  review_id: 9,
  platform: "Flipkart",
  source_id: "incoming-500g",
  reason: "Conflicting or incomplete variant details.",
  source_payload: {
    product_name: "Acme Milk",
    brand: "Acme",
    variant: { size: "" },
  },
  candidates: [],
};

afterEach(() => {
  cleanup();
});

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  api.get.mockImplementation((path) => {
    if (path === "/product-master/variants") {
      return Promise.resolve({
        data: {
          data: [product],
          total_count: 1,
          total_pages: 1,
        },
      });
    }
    if (path === "/product-master/variants/42") {
      return Promise.resolve({
        data: {
          data: {
            ...product,
            offers: [
              { offer_id: 1, platform: "Amazon", price: 4.99 },
              { offer_id: 2, platform: "Flipkart", price: 5.19 },
              { offer_id: 3, platform: "Zepto", price: 4.79 },
            ],
          },
        },
      });
    }
    if (path === "/product-master/categories") {
      return Promise.resolve({
        data: {
          data: [
            {
              id: 7,
              name: "Milk",
              category_path: "Food > Dairy > Milk",
            },
          ],
        },
      });
    }
    if (path === "/product-master/marketplaces") {
      return Promise.resolve({
        data: {
          data: [{ key: "Amazon", name: "Amazon" }],
        },
      });
    }
    if (path === "/product-master/reviews") {
      return Promise.resolve({
        data: { data: [review] },
      });
    }
    if (path === "/product-master/stats") {
      return Promise.resolve({
        data: {
          total_variants: 1,
          deduplicated_variants: 1,
          pending_reviews: 1,
          total_categories: 1,
          aligned_categories: 0,
        },
      });
    }
    throw new Error(`Unexpected Product Master request: ${path}`);
  });
});

afterEach(() => {
  vi.clearAllMocks();
});

describe("deduplicated Product Master screen", () => {
  it("shows one representative row with all marketplace offers in its details", async () => {
    render(<CleanProductMaster />);

    expect(await screen.findByText("Acme Milk 500 g")).toBeTruthy();
    expect(screen.getByText("Food > Dairy > Milk")).toBeTruthy();
    expect(screen.getByText(/variant_accuracy=3/)).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", {
        name: "Show offers for Acme Milk 500 g",
      }),
    );

    expect(await screen.findByText("Flipkart")).toBeTruthy();
    expect(screen.getByText("Zepto")).toBeTruthy();
    expect(screen.getAllByText(/₹4\.99/).length).toBeGreaterThan(0);
  });

  it("rechecks a new-product acceptance and lets the reviewer link the discovered candidate", async () => {
    const candidate = {
      master_id: 42,
      product_name: "Acme Milk 500 g",
      brand: "Acme",
      size: "500g",
    };
    api.post
      .mockResolvedValueOnce({
        data: {
          data: {
            action: "review",
            reason: "A possible matching product was found.",
            candidates: [candidate],
          },
        },
      })
      .mockResolvedValueOnce({
        data: { data: { action: "linked", master_id: 42 } },
      });

    render(<CleanProductMaster />);
    fireEvent.click(await screen.findByRole("button", { name: /Incoming review/ }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Review & resolve" }),
    );
    fireEvent.change(screen.getByLabelText("Size / quantity"), {
      target: { value: "500 g" },
    });
    fireEvent.change(
      screen.getByLabelText("HBD category for review 9"),
      { target: { value: "7" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "Accept as new" }));

    expect(
      await screen.findByText(/possible existing match for review #9/i),
    ).toBeTruthy();
    expect((await screen.findAllByText(/candidate/)).length).toBeGreaterThan(0);
    fireEvent.click(
      screen.getByRole("button", { name: "Link to #42" }),
    );

    await waitFor(() => {
      expect(api.post).toHaveBeenLastCalledWith(
        "/product-master/reviews/9/accept",
        expect.objectContaining({
          master_id: 42,
          product_category_id: 7,
          variant: expect.objectContaining({ size: "500 g" }),
        }),
      );
    });
    expect(
      await screen.findByText("Review resolved to Product Master #42."),
    ).toBeTruthy();
  });
});
