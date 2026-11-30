import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CategoryMapper from "./CategoryMapper";
import api from "../../configs/api";

vi.mock("../../configs/api", () => ({
  default: { get: vi.fn(), post: vi.fn() },
}));

const businesses = [
  { id: 1, name: "Shopping", level: 1, parent_id: null },
  { id: 2, name: "Kirana Stores", level: 2, parent_id: 1 },
  { id: 3, name: "Services", level: 1, parent_id: null },
];
const rice = {
  id: 101,
  category_path: "Food > Rice",
  marketplace_name: "Test catalogue",
};
const tea = {
  id: 102,
  category_path: "Drinks > Tea",
  marketplace_name: "Test catalogue",
};

function response(categories = [rice], page = 1, enabled = true) {
  return {
    data: {
      status: "success",
      data: {
        canonical_categories: { data: businesses, total_pages: 1 },
        product_categories: {
          data: categories,
          current_page: page,
          total_pages: 2,
          total_count: 51,
        },
        source_categories: null,
        capabilities: { business_product_associations: enabled },
      },
    },
  };
}

async function selectMapping() {
  await screen.findByRole("option", { name: "Shopping" });
  fireEvent.change(screen.getByLabelText("Business category"), {
    target: { value: "1" },
  });
  fireEvent.change(screen.getByLabelText("Business subcategory"), {
    target: { value: "2" },
  });
  fireEvent.click(await screen.findByRole("checkbox", { name: /Food > Rice/ }));
}

beforeEach(() => {
  api.get.mockReset();
  api.post.mockReset();
  api.get.mockImplementation((_path, { params }) =>
    Promise.resolve(
      response(
        params.product_page === 2 ? [tea] : [rice],
        params.product_page || 1,
      ),
    ),
  );
  api.post.mockResolvedValue({
    data: { status: "success", data: { saved: 1, skipped: 0 } },
  });
});
afterEach(cleanup);

describe("category-only mapping", () => {
  it("saves category IDs in one request without any raw source backlog", async () => {
    render(<CategoryMapper />);
    await selectMapping();
    fireEvent.click(
      screen.getByRole("button", { name: "Save category mappings" }),
    );
    await screen.findByText("1 category mapping(s) added. 0 already mapped.");
    expect(api.post.mock.calls).toEqual([
      [
        "/mapping/map-category",
        {
          business_category_id: 1,
          business_subcategory_id: 2,
          product_category_ids: [101],
          mapping_type: "carries_products",
        },
      ],
    ]);
    expect(
      api.get.mock.calls.every(
        ([path, { params }]) =>
          path === "/mapping/categories" && params.scope === "associations",
      ),
    ).toBe(true);
    expect(screen.queryByText(/unmapped source/i)).toBeNull();
  });

  it("keeps category selections across pages and searches", async () => {
    render(<CategoryMapper />);
    await selectMapping();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(
      await screen.findByRole("checkbox", { name: /Drinks > Tea/ }),
    );
    fireEvent.change(screen.getByLabelText("Search product categories"), {
      target: { value: "rice" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await waitFor(() =>
      expect(
        api.get.mock.calls.some(
          ([, { params }]) =>
            params.product_search === "rice" && params.product_page === 1,
        ),
      ).toBe(true),
    );
    expect(
      (await screen.findByRole("checkbox", { name: /Food > Rice/ })).checked,
    ).toBe(true);
    fireEvent.click(
      screen.getByRole("button", { name: "Save category mappings" }),
    );
    await screen.findByText(/category mapping\(s\) added/);
    expect(api.post.mock.calls[0][1].product_category_ids).toEqual([101, 102]);
  });

  it("preserves selections on save failure for retry", async () => {
    api.post.mockRejectedValueOnce({
      response: { data: { message: "Approval required" } },
    });
    render(<CategoryMapper />);
    await selectMapping();
    fireEvent.click(
      screen.getByRole("button", { name: "Save category mappings" }),
    );
    await screen.findByRole("alert");
    expect(screen.getByText("Approval required")).toBeTruthy();
    expect(screen.getByRole("checkbox", { name: /Food > Rice/ }).checked).toBe(
      true,
    );
    fireEvent.click(
      screen.getByRole("button", { name: "Save category mappings" }),
    );
    await screen.findByText(/category mapping\(s\) added/);
    expect(api.post.mock.calls).toHaveLength(2);
  });

  it("blocks saves when storage is disabled", async () => {
    api.get.mockResolvedValue(response([rice], 1, false));
    render(<CategoryMapper />);
    await selectMapping();
    expect(
      screen.getByRole("button", { name: "Save category mappings" }).disabled,
    ).toBe(true);
    expect(api.post).not.toHaveBeenCalled();
  });

  it("requires a valid business subcategory after changing the parent", async () => {
    render(<CategoryMapper />);
    await selectMapping();
    fireEvent.change(screen.getByLabelText("Business category"), {
      target: { value: "3" },
    });
    expect(screen.getByLabelText("Business subcategory").value).toBe("");
    expect(
      screen.getByRole("button", { name: "Save category mappings" }).disabled,
    ).toBe(true);
    expect(
      screen.getByText("This business category has no active subcategories."),
    ).toBeTruthy();
  });

  it("ignores an older product category response after a new search", async () => {
    let resolveOld;
    api.get.mockImplementation((_path, { params }) => {
      if (!params.product_page) return Promise.resolve(response());
      if (params.product_search === "tea")
        return Promise.resolve(response([tea]));
      return new Promise((resolve) => {
        resolveOld = resolve;
      });
    });
    render(<CategoryMapper />);
    await screen.findByRole("option", { name: "Shopping" });
    fireEvent.change(screen.getByLabelText("Search product categories"), {
      target: { value: "tea" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    await screen.findByRole("checkbox", { name: /Drinks > Tea/ });
    await act(async () => resolveOld(response([rice])));
    expect(screen.queryByRole("checkbox", { name: /Food > Rice/ })).toBeNull();
    expect(screen.getByRole("checkbox", { name: /Drinks > Tea/ })).toBeTruthy();
  });

  it("locks category edits while a save is pending", async () => {
    let finish;
    api.post.mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    render(<CategoryMapper />);
    await selectMapping();
    fireEvent.click(
      screen.getByRole("button", { name: "Save category mappings" }),
    );
    expect(screen.getByLabelText("Business category").disabled).toBe(true);
    expect(screen.getByRole("checkbox", { name: /Food > Rice/ }).disabled).toBe(
      true,
    );
    await act(async () =>
      finish({ data: { status: "success", data: { saved: 0, skipped: 1 } } }),
    );
    expect(
      screen.getByText("0 category mapping(s) added. 1 already mapped."),
    ).toBeTruthy();
  });

  it("loads all business category pages and supports the existing product category alias", async () => {
    api.get.mockImplementation((_path, { params }) => {
      const result = response();
      result.data.data.product_service_categories =
        result.data.data.product_categories;
      delete result.data.data.product_categories;
      result.data.data.canonical_categories = {
        data: params.category_page === 2 ? [businesses[1]] : [businesses[0]],
        total_pages: 2,
      };
      return Promise.resolve(result);
    });
    render(<CategoryMapper />);
    await selectMapping();
    expect(
      api.get.mock.calls.some(([, { params }]) => params.category_page === 2),
    ).toBe(true);
    expect(
      screen.getByRole("button", { name: "Save category mappings" }).disabled,
    ).toBe(false);
  });

  it("enforces the 100-category limit without discarding earlier selections", async () => {
    const categories = Array.from({ length: 101 }, (_, index) => ({
      id: 1000 + index,
      category_path: `Category ${index}`,
      marketplace_name: "Test",
    }));
    api.get.mockResolvedValue(response(categories));
    render(<CategoryMapper />);
    await screen.findByRole("checkbox", { name: /Category 100/ });
    screen
      .getAllByRole("checkbox")
      .forEach((checkbox) => fireEvent.click(checkbox));
    expect(
      screen.getByText("Select no more than 100 product categories."),
    ).toBeTruthy();
    expect(
      screen.getAllByRole("checkbox").filter((checkbox) => checkbox.checked),
    ).toHaveLength(100);
  });

  it("keeps selections when the save response cannot confirm success", async () => {
    api.post.mockResolvedValue({ data: { status: "success", data: {} } });
    render(<CategoryMapper />);
    await selectMapping();
    fireEvent.click(
      screen.getByRole("button", { name: "Save category mappings" }),
    );
    await screen.findByRole("alert");
    expect(screen.getByRole("checkbox", { name: /Food > Rice/ }).checked).toBe(
      true,
    );
    expect(screen.getByText(/Retry to confirm the mapping/)).toBeTruthy();
  });
});
