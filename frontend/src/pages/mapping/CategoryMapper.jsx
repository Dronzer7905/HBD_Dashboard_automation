import { useEffect, useMemo, useState } from "react";
import api from "../../configs/api";

const CATEGORY_PAGE_SIZE = 200;
const PRODUCT_PAGE_SIZE = 50;
const MAX_SELECTION = 100;

function payload(response) {
  const data = response?.data?.data;
  if (!data || typeof data !== "object") {
    throw new Error("The category mapping API returned an invalid response.");
  }
  return data;
}

function errorMessage(error, fallback) {
  return error?.response?.data?.message || error?.message || fallback;
}

function categoryPath(category) {
  return (
    category.category_path ||
    [
      category.category_name,
      category.subcategory_name,
      category.child_category_name,
    ]
      .filter(Boolean)
      .join(" > ")
  );
}

export default function CategoryMapper() {
  const [businessCategories, setBusinessCategories] = useState([]);
  const [businessLoading, setBusinessLoading] = useState(true);
  const [businessError, setBusinessError] = useState("");
  const [businessId, setBusinessId] = useState("");
  const [subcategoryId, setSubcategoryId] = useState("");
  const [productCategories, setProductCategories] = useState([]);
  const [selectedCategories, setSelectedCategories] = useState([]);
  const [productLoading, setProductLoading] = useState(true);
  const [productError, setProductError] = useState("");
  const [query, setQuery] = useState({ page: 1, search: "" });
  const [searchInput, setSearchInput] = useState("");
  const [totalPages, setTotalPages] = useState(1);
  const [totalCount, setTotalCount] = useState(0);
  const [capabilities, setCapabilities] = useState(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let active = true;
    async function loadBusinessCategories() {
      setBusinessLoading(true);
      setBusinessError("");
      try {
        const rows = [];
        let pages = 1;
        for (let page = 1; page <= pages; page += 1) {
          const data = payload(
            await api.get("/mapping/categories", {
              params: {
                scope: "associations",
                category_page: page,
                category_limit: CATEGORY_PAGE_SIZE,
                product_limit: 1,
              },
            }),
          );
          if (!active) return;
          if (!Array.isArray(data.canonical_categories?.data)) {
            throw new Error(
              "The business category list is missing from the API response.",
            );
          }
          rows.push(...data.canonical_categories.data);
          pages = data.canonical_categories.total_pages || 1;
          if (page === 1) setCapabilities(data.capabilities || null);
        }
        setBusinessCategories(rows);
      } catch (error) {
        if (active)
          setBusinessError(
            errorMessage(error, "Unable to load business categories."),
          );
      } finally {
        if (active) setBusinessLoading(false);
      }
    }
    loadBusinessCategories();
    return () => {
      active = false;
    };
  }, [reload]);

  useEffect(() => {
    let active = true;
    async function loadProductCategories() {
      setProductLoading(true);
      setProductError("");
      try {
        const data = payload(
          await api.get("/mapping/categories", {
            params: {
              scope: "associations",
              category_limit: 1,
              product_page: query.page,
              product_limit: PRODUCT_PAGE_SIZE,
              product_search: query.search || undefined,
            },
          }),
        );
        if (!active) return;
        const result =
          data.product_categories || data.product_service_categories;
        if (!Array.isArray(result?.data)) {
          throw new Error(
            "The product category list is missing from the API response.",
          );
        }
        setProductCategories(result.data);
        setTotalPages(result.total_pages || 1);
        setTotalCount(result.total_count || 0);
        setCapabilities(data.capabilities || null);
      } catch (error) {
        if (active)
          setProductError(
            errorMessage(error, "Unable to load product categories."),
          );
      } finally {
        if (active) setProductLoading(false);
      }
    }
    loadProductCategories();
    return () => {
      active = false;
    };
  }, [query, reload]);

  const businessOptions = useMemo(
    () =>
      businessCategories.filter(
        (category) => category.level === 1 && category.parent_id == null,
      ),
    [businessCategories],
  );
  const subcategoryOptions = useMemo(
    () =>
      businessCategories.filter(
        (category) =>
          category.level === 2 &&
          Number(category.parent_id) === Number(businessId),
      ),
    [businessCategories, businessId],
  );
  const enabled = capabilities?.business_product_associations === true;
  const canSave =
    enabled &&
    businessId &&
    subcategoryId &&
    selectedCategories.length > 0 &&
    !saving &&
    !businessLoading &&
    !businessError;

  function toggleCategory(category) {
    if (selectedCategories.some((row) => row.id === category.id)) {
      setSelectedCategories((rows) =>
        rows.filter((row) => row.id !== category.id),
      );
    } else if (selectedCategories.length >= MAX_SELECTION) {
      setMessage({
        type: "error",
        text: `Select no more than ${MAX_SELECTION} product categories.`,
      });
    } else {
      setSelectedCategories((rows) => [...rows, category]);
    }
  }

  async function saveMapping() {
    if (!canSave) return;
    setSaving(true);
    setMessage(null);
    try {
      const response = await api.post("/mapping/map-category", {
        business_category_id: Number(businessId),
        business_subcategory_id: Number(subcategoryId),
        product_category_ids: selectedCategories.map((category) => category.id),
        mapping_type: "carries_products",
      });
      const result = payload(response);
      if (
        response.data.status !== "success" ||
        !Number.isInteger(result.saved) ||
        !Number.isInteger(result.skipped)
      ) {
        throw new Error(
          "The mapping API returned an invalid save response. Retry to confirm the mapping.",
        );
      }
      setMessage({
        type: "success",
        text: `${result.saved} category mapping(s) added. ${result.skipped} already mapped.`,
      });
      setSelectedCategories([]);
    } catch (error) {
      setMessage({
        type: "error",
        text: errorMessage(error, "Unable to save category mappings."),
      });
    } finally {
      setSaving(false);
    }
  }

  const inputClass =
    "w-full rounded-lg border border-blue-gray-200 bg-white px-3 py-2 text-sm disabled:opacity-60";
  return (
    <main className="min-h-screen bg-blue-gray-50/50 p-4 md:p-6">
      <div className="mx-auto max-w-7xl">
        <h1 className="text-2xl font-bold text-blue-gray-900">
          Business to Product Category Mapping
        </h1>
        <p className="mb-6 mt-2 text-sm text-blue-gray-600">
          Link a business category and subcategory to the product categories it
          carries.
        </p>
        {message && (
          <div
            role={message.type === "error" ? "alert" : "status"}
            className={`mb-5 flex justify-between gap-4 rounded-lg border p-4 text-sm ${
              message.type === "error"
                ? "border-red-200 bg-red-50 text-red-800"
                : "border-green-200 bg-green-50 text-green-800"
            }`}
          >
            <p>{message.text}</p>
            <button
              type="button"
              className="font-semibold underline"
              onClick={() => setMessage(null)}
            >
              Dismiss
            </button>
          </div>
        )}
        {capabilities && !enabled && (
          <p
            role="alert"
            className="mb-5 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900"
          >
            {capabilities.limitation ||
              "Category mapping storage is disabled. Contact your administrator."}
          </p>
        )}
        <div className="grid items-start gap-6 lg:grid-cols-2">
          <section className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-sm">
            <h2 className="mb-4 text-lg font-semibold text-blue-gray-900">
              1. Select business categories
            </h2>
            {businessError && (
              <p role="alert" className="mb-3 text-sm text-red-700">
                {businessError}
              </p>
            )}
            {businessLoading && (
              <p role="status" className="mb-3 text-sm">
                Loading business categories...
              </p>
            )}
            <label
              className="mb-2 block text-sm font-medium"
              htmlFor="business-category"
            >
              Business category
            </label>
            <select
              id="business-category"
              className={inputClass}
              value={businessId}
              disabled={saving || businessLoading || Boolean(businessError)}
              onChange={(event) => {
                setBusinessId(event.target.value);
                setSubcategoryId("");
              }}
            >
              <option value="">Select a business category</option>
              {businessOptions.map((category) => (
                <option key={category.id} value={category.id}>
                  {category.name}
                </option>
              ))}
            </select>
            <label
              className="mb-2 mt-4 block text-sm font-medium"
              htmlFor="business-subcategory"
            >
              Business subcategory
            </label>
            <select
              id="business-subcategory"
              className={inputClass}
              value={subcategoryId}
              disabled={
                !businessId ||
                saving ||
                businessLoading ||
                Boolean(businessError)
              }
              onChange={(event) => setSubcategoryId(event.target.value)}
            >
              <option value="">Select a business subcategory</option>
              {subcategoryOptions.map((category) => (
                <option key={category.id} value={category.id}>
                  {category.name}
                </option>
              ))}
            </select>
            {!businessLoading &&
              !businessError &&
              businessOptions.length === 0 && (
                <p className="mt-3 text-sm text-blue-gray-600">
                  No active business categories are available.
                </p>
              )}
            {businessId && subcategoryOptions.length === 0 && (
              <p className="mt-3 text-sm text-blue-gray-600">
                This business category has no active subcategories.
              </p>
            )}
            <h3 className="mb-3 mt-6 font-semibold">
              Selected product categories ({selectedCategories.length}/
              {MAX_SELECTION})
            </h3>
            <ul className="space-y-2">
              {selectedCategories.map((category) => (
                <li
                  key={category.id}
                  className="flex items-center justify-between gap-3 rounded-lg bg-blue-gray-50 p-3 text-sm"
                >
                  <span>
                    {categoryPath(category)}{" "}
                    <span className="text-blue-gray-500">
                      ({category.marketplace_name})
                    </span>
                  </span>
                  <button
                    type="button"
                    className="font-semibold text-red-700"
                    disabled={saving}
                    aria-label={`Remove ${categoryPath(category)}`}
                    onClick={() => toggleCategory(category)}
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
            {selectedCategories.length === 0 && (
              <p className="text-sm text-blue-gray-500">
                Select product categories from the list.
              </p>
            )}
            <button
              type="button"
              disabled={!canSave}
              onClick={saveMapping}
              className="mt-6 w-full rounded-lg bg-blue-600 px-4 py-3 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
            >
              {saving
                ? "Saving category mappings..."
                : "Save category mappings"}
            </button>
          </section>
          <section
            className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-sm"
            aria-busy={productLoading}
          >
            <h2 className="mb-4 text-lg font-semibold text-blue-gray-900">
              2. Select product categories
            </h2>
            <form
              className="mb-4 flex gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                setQuery({ page: 1, search: searchInput.trim() });
              }}
            >
              <label htmlFor="product-category-search" className="sr-only">
                Search product categories
              </label>
              <input
                id="product-category-search"
                className={inputClass}
                value={searchInput}
                placeholder="Search product categories"
                disabled={saving}
                onChange={(event) => setSearchInput(event.target.value)}
              />
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg border px-4 py-2 text-sm font-semibold"
              >
                Search
              </button>
            </form>
            {productError && (
              <p role="alert" className="mb-3 text-sm text-red-700">
                {productError}
              </p>
            )}
            {productLoading ? (
              <p role="status" className="py-8 text-center text-sm">
                Loading product categories...
              </p>
            ) : (
              <div className="max-h-[28rem] overflow-y-auto">
                {!productError && productCategories.length === 0 && (
                  <p className="py-8 text-center text-sm">
                    No product categories found.
                  </p>
                )}
                {!productError &&
                  productCategories.map((category) => (
                    <label
                      key={category.id}
                      className="flex cursor-pointer items-start gap-3 border-b border-blue-gray-50 py-3 text-sm"
                    >
                      <input
                        type="checkbox"
                        className="mt-1"
                        disabled={saving}
                        checked={selectedCategories.some(
                          (row) => row.id === category.id,
                        )}
                        onChange={() => toggleCategory(category)}
                      />
                      <span>
                        <span className="block font-medium">
                          {categoryPath(category)}
                        </span>
                        <span className="text-xs text-blue-gray-500">
                          {category.marketplace_name} / Category #{category.id}
                        </span>
                      </span>
                    </label>
                  ))}
              </div>
            )}
            <div className="mt-4 flex items-center justify-between gap-3 text-sm">
              <button
                type="button"
                disabled={saving || productLoading || query.page <= 1}
                onClick={() =>
                  setQuery((current) => ({
                    ...current,
                    page: current.page - 1,
                  }))
                }
                className="rounded border px-3 py-2 disabled:opacity-40"
              >
                Previous
              </button>
              <span>
                Page {query.page} of {totalPages} ({totalCount} categories)
              </span>
              <button
                type="button"
                disabled={saving || productLoading || query.page >= totalPages}
                onClick={() =>
                  setQuery((current) => ({
                    ...current,
                    page: current.page + 1,
                  }))
                }
                className="rounded border px-3 py-2 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </section>
        </div>
        {(businessError || productError) && (
          <button
            type="button"
            disabled={saving}
            className="mt-4 text-sm font-semibold text-blue-700 underline"
            onClick={() => setReload((value) => value + 1)}
          >
            Retry loading categories
          </button>
        )}
      </div>
    </main>
  );
}
