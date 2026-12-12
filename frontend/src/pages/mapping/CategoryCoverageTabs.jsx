import { useCallback, useEffect, useState } from "react";
import api from "../../configs/api";

const PAGE_SIZE = 50;
const MARKETPLACES = [
  "all",
  "Amazon",
  "Flipkart",
  "JioMart",
  "IndiaMART",
  "BigBasket",
  "DMart",
  "Blinkit",
  "Zepto",
];

function extractPayload(response) {
  const data = response?.data?.data;
  if (!data || typeof data !== "object") {
    throw new Error("Invalid response from category coverage API.");
  }
  return data;
}

function formatNumber(val) {
  return Number(val || 0).toLocaleString();
}

function StatusBadge({ status }) {
  if (status === "CHA_MAPPED") {
    return (
      <span className="inline-flex items-center rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
        CHA Mapped
      </span>
    );
  }
  if (status === "UNMAPPED") {
    return (
      <span className="inline-flex items-center rounded-full border border-red-200 bg-red-50 px-2.5 py-0.5 text-xs font-semibold text-red-700">
        Unmapped
      </span>
    );
  }
  if (status === "MISSING_OR_NOISE") {
    return (
      <span className="inline-flex items-center rounded-full border border-gray-200 bg-gray-100 px-2.5 py-0.5 text-xs font-semibold text-gray-700">
        Missing / Noise
      </span>
    );
  }
  if (status === "UNMAPPED_VALID_CAT") {
    return (
      <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
        Needs Mapping
      </span>
    );
  }
  return (
    <span className="inline-flex items-center rounded-full border border-amber-200 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-800">
      CHA Unmapped
    </span>
  );
}

export default function CategoryCoverageTabs() {
  const [activeTab, setActiveTab] = useState("products"); // "products" | "listings"

  // ── Products Tab State ──────────────────────────────────────────────────
  const [prodSummary, setProdSummary] = useState(null);
  const [prodUnmappedByMp, setProdUnmappedByMp] = useState([]);
  const [prodItems, setProdItems] = useState([]);
  const [prodPagination, setProdPagination] = useState({ page: 1, total_pages: 1, total: 0 });
  const [prodLoading, setProdLoading] = useState(true);
  const [prodError, setProdError] = useState("");
  const [prodQuery, setProdQuery] = useState({
    page: 1,
    search: "",
    marketplace: "all",
    status: "all",
    level: "all",
    sort_by: "product_count",
    sort_dir: "desc",
  });
  const [prodSearchInput, setProdSearchInput] = useState("");

  // ── Listings Tab State ──────────────────────────────────────────────────
  const [listSummary, setListSummary] = useState(null);
  const [listItems, setListItems] = useState([]);
  const [listPagination, setListPagination] = useState({ page: 1, total_pages: 1, total: 0 });
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState("");
  const [listQuery, setListQuery] = useState({
    page: 1,
    source: "listing_master",
    search: "",
    group_by: "category",
    status: "all",
    sort_by: "listing_count",
    sort_dir: "desc",
  });
  const [listSearchInput, setListSearchInput] = useState("");

  const loadProducts = useCallback(async (q, forceRefresh = false) => {
    setProdLoading(true);
    setProdError("");
    try {
      const data = extractPayload(
        await api.get("/category-coverage/products", {
          params: {
            page: q.page,
            limit: PAGE_SIZE,
            marketplace: q.marketplace,
            status: q.status,
            level: q.level,
            search: q.search || undefined,
            sort_by: q.sort_by,
            sort_dir: q.sort_dir,
            refresh: forceRefresh ? "true" : undefined,
          },
        }),
      );
      setProdSummary(data.summary || null);
      setProdUnmappedByMp(data.unmapped_by_marketplace || []);
      setProdItems(data.items || []);
      setProdPagination(data.pagination || { page: 1, total_pages: 1, total: 0 });
    } catch (err) {
      setProdError(err?.response?.data?.message || err?.message || "Failed to load product category counts.");
    } finally {
      setProdLoading(false);
    }
  }, []);

  const loadListings = useCallback(async (q, forceRefresh = false) => {
    setListLoading(true);
    setListError("");
    try {
      const data = extractPayload(
        await api.get("/category-coverage/listings", {
          params: {
            page: q.page,
            limit: PAGE_SIZE,
            source: q.source,
            group_by: q.group_by,
            status: q.status,
            search: q.search || undefined,
            sort_by: q.sort_by,
            sort_dir: q.sort_dir,
            refresh: forceRefresh ? "true" : undefined,
          },
        }),
      );
      setListSummary(data.summary || null);
      setListItems(data.items || []);
      setListPagination(data.pagination || { page: 1, total_pages: 1, total: 0 });
    } catch (err) {
      setListError(err?.response?.data?.message || err?.message || "Failed to load listing category counts.");
    } finally {
      setListLoading(false);
    }
  }, []);

  useEffect(() => {
    if (activeTab === "products") {
      loadProducts(prodQuery);
    }
  }, [activeTab, prodQuery, loadProducts]);

  useEffect(() => {
    if (activeTab === "listings") {
      loadListings(listQuery);
    }
  }, [activeTab, listQuery, loadListings]);

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-4 md:p-6">
      <header className="rounded-2xl border border-blue-gray-100 bg-white p-6 shadow-sm">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div>
            <h1 className="text-2xl font-extrabold text-blue-gray-900">
              Category-Wise Product &amp; Listing Coverage
            </h1>
            <p className="mt-1 text-sm text-blue-gray-600">
              Live category/subcategory counts, unmapped totals, and CityHangaround crosswalk coverage.
            </p>
          </div>
          <button
            type="button"
            onClick={() =>
              activeTab === "products"
                ? loadProducts(prodQuery, true)
                : loadListings(listQuery, true)
            }
            className="inline-flex items-center justify-center rounded-lg border border-blue-200 bg-blue-50 px-4 py-2 text-xs font-bold text-blue-700 hover:bg-blue-100"
          >
            Refresh Counts
          </button>
        </div>

        <div role="tablist" aria-label="Category coverage tabs" className="mt-5 flex gap-2 border-b border-blue-gray-100">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "products"}
            onClick={() => setActiveTab("products")}
            className={`border-b-2 px-5 py-2.5 text-sm font-bold transition ${
              activeTab === "products"
                ? "border-blue-600 text-blue-700"
                : "border-transparent text-blue-gray-600 hover:text-blue-gray-900"
            }`}
          >
            Product Category Counts
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === "listings"}
            onClick={() => setActiveTab("listings")}
            className={`border-b-2 px-5 py-2.5 text-sm font-bold transition ${
              activeTab === "listings"
                ? "border-blue-600 text-blue-700"
                : "border-transparent text-blue-gray-600 hover:text-blue-gray-900"
            }`}
          >
            Listing Category Counts
          </button>
        </div>
      </header>

      {/* ═══════════════════════════════════════════════════════════════════
          TAB 1: PRODUCT CATEGORY COUNTS
         ═══════════════════════════════════════════════════════════════════ */}
      {activeTab === "products" && (
        <section className="space-y-5">
          {prodSummary && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-blue-gray-500">Total Products</p>
                <p className="mt-1 text-2xl font-extrabold text-blue-gray-900">
                  {formatNumber(prodSummary.total_products)}
                </p>
                <p className="mt-1 text-xs text-blue-gray-500">
                  Across {formatNumber(prodSummary.total_categories)} categories
                </p>
              </div>
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-emerald-700">Mapped to Category</p>
                <p className="mt-1 text-2xl font-extrabold text-emerald-900">
                  {formatNumber(prodSummary.mapped_products)}
                </p>
                <p className="mt-1 text-xs font-semibold text-emerald-700">
                  {prodSummary.coverage_percent}% internal coverage
                </p>
              </div>
              <div className="rounded-xl border border-red-200 bg-red-50/40 p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-red-700">Unmapped Products</p>
                <p className="mt-1 text-2xl font-extrabold text-red-900">
                  {formatNumber(prodSummary.unmapped_products)}
                </p>
                <button
                  type="button"
                  onClick={() => setProdQuery((q) => ({ ...q, page: 1, status: "unmapped" }))}
                  className="mt-1 text-xs font-bold text-red-700 underline"
                >
                  Filter unmapped only
                </button>
              </div>
              <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-blue-700">CHA Crosswalk Mapped</p>
                <p className="mt-1 text-2xl font-extrabold text-blue-900">
                  {formatNumber(prodSummary.cha_mapped_products)}
                </p>
                <p className="mt-1 text-xs font-semibold text-blue-700">
                  {prodSummary.cha_coverage_percent}% ready for CHA
                </p>
              </div>
            </div>
          )}

          {prodUnmappedByMp.length > 0 && prodQuery.status !== "unmapped" && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
              <span>
                <strong>Unmapped Breakdown:</strong>{" "}
                {prodUnmappedByMp
                  .map((u) => `${u.marketplace_name}: ${formatNumber(u.product_count)}`)
                  .join(" • ")}
              </span>
              <button
                type="button"
                onClick={() => setProdQuery((q) => ({ ...q, page: 1, status: "unmapped" }))}
                className="font-bold underline"
              >
                Inspect Unmapped
              </button>
            </div>
          )}

          <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-xs">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setProdQuery((q) => ({ ...q, page: 1, search: prodSearchInput.trim() }));
              }}
              className="flex flex-wrap items-center gap-3"
            >
              <input
                type="text"
                aria-label="Search product categories"
                value={prodSearchInput}
                onChange={(e) => setProdSearchInput(e.target.value)}
                placeholder="Search category, path, or CHA target..."
                className="min-w-[220px] flex-1 rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              />
              <select
                aria-label="Filter product marketplace"
                value={prodQuery.marketplace}
                onChange={(e) =>
                  setProdQuery((q) => ({ ...q, page: 1, marketplace: e.target.value }))
                }
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              >
                {MARKETPLACES.map((mp) => (
                  <option key={mp} value={mp}>
                    {mp === "all" ? "All Marketplaces" : mp}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter product mapping status"
                value={prodQuery.status}
                onChange={(e) =>
                  setProdQuery((q) => ({ ...q, page: 1, status: e.target.value }))
                }
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              >
                <option value="all">All Categories</option>
                <option value="mapped">With Products (&gt;0)</option>
                <option value="cha_mapped">CHA Mapped</option>
                <option value="cha_unmapped">CHA Unmapped</option>
                <option value="unmapped">Unmapped Products</option>
              </select>
              <select
                aria-label="Sort product categories"
                value={`${prodQuery.sort_by}:${prodQuery.sort_dir}`}
                onChange={(e) => {
                  const [sb, sd] = e.target.value.split(":");
                  setProdQuery((q) => ({ ...q, page: 1, sort_by: sb, sort_dir: sd }));
                }}
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              >
                <option value="product_count:desc">Count (High → Low)</option>
                <option value="product_count:asc">Count (Low → High)</option>
                <option value="category_name:asc">Name (A → Z)</option>
                <option value="marketplace_name:asc">Marketplace (A → Z)</option>
              </select>
              <button
                type="submit"
                className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-bold text-white hover:bg-blue-700"
              >
                Apply
              </button>
            </form>

            {prodError && (
              <div role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800">
                {prodError}
              </div>
            )}

            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-blue-gray-100 bg-blue-gray-50/70 text-xs uppercase text-blue-gray-600">
                    <th className="px-3 py-2.5">Marketplace</th>
                    <th className="px-3 py-2.5">Category Path</th>
                    <th className="px-3 py-2.5">Level</th>
                    <th className="px-3 py-2.5">CHA Target Category</th>
                    <th className="px-3 py-2.5 text-right">Products</th>
                    <th className="px-3 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-blue-gray-100">
                  {prodLoading ? (
                    <tr>
                      <td colSpan={6} className="px-3 py-8 text-center text-blue-gray-500">
                        Loading product category counts...
                      </td>
                    </tr>
                  ) : prodItems.length === 0 ? (
                    <tr>
                      <td colSpan={6} className="px-3 py-8 text-center text-blue-gray-500">
                        No matching product categories found.
                      </td>
                    </tr>
                  ) : (
                    prodItems.map((row, idx) => (
                      <tr key={`${row.category_id ?? "unmapped"}-${row.marketplace_name}-${idx}`} className="hover:bg-blue-gray-50/40">
                        <td className="px-3 py-2.5 font-semibold text-blue-gray-800">{row.marketplace_name}</td>
                        <td className="px-3 py-2.5 text-blue-gray-800">{row.category_path || row.category_name}</td>
                        <td className="px-3 py-2.5 text-blue-gray-600">{row.category_level ?? "—"}</td>
                        <td className="px-3 py-2.5 text-blue-gray-700">
                          {row.cha_product_category_name
                            ? `${row.cha_product_category_name} (#${row.cha_product_category_id})`
                            : "—"}
                        </td>
                        <td className="px-3 py-2.5 text-right font-bold text-blue-gray-900">
                          {formatNumber(row.product_count)}
                        </td>
                        <td className="px-3 py-2.5">
                          <StatusBadge status={row.status} />
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <div className="mt-4 flex items-center justify-between text-xs text-blue-gray-600">
              <span>
                Showing page {prodPagination.page} of {prodPagination.total_pages} ({formatNumber(prodPagination.total)} rows)
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={prodPagination.page <= 1}
                  onClick={() => setProdQuery((q) => ({ ...q, page: Math.max(1, q.page - 1) }))}
                  className="rounded border border-blue-gray-200 px-3 py-1 font-semibold disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={prodPagination.page >= prodPagination.total_pages}
                  onClick={() => setProdQuery((q) => ({ ...q, page: q.page + 1 }))}
                  className="rounded border border-blue-gray-200 px-3 py-1 font-semibold disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* ═══════════════════════════════════════════════════════════════════
          TAB 2: LISTING CATEGORY COUNTS
         ═══════════════════════════════════════════════════════════════════ */}
      {activeTab === "listings" && (
        <section className="space-y-5">
          {listSummary && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-blue-gray-500">Total Listings</p>
                <p className="mt-1 text-2xl font-extrabold text-blue-gray-900">
                  {formatNumber(listSummary.total_listings)}
                </p>
                <p className="mt-1 text-xs text-blue-gray-500">
                  {formatNumber(listSummary.total_categories)} distinct categories
                </p>
              </div>
              <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-emerald-700">With Raw Category</p>
                <p className="mt-1 text-2xl font-extrabold text-emerald-900">
                  {formatNumber(listSummary.with_raw_category)}
                </p>
                <p className="mt-1 text-xs font-semibold text-emerald-700">
                  {listSummary.coverage_percent}% categorized
                </p>
              </div>
              <div className="rounded-xl border border-red-200 bg-red-50/40 p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-red-700">
                  {listQuery.source === "listing_master" ? "Missing / Noise" : "Unmapped Listings"}
                </p>
                <p className="mt-1 text-2xl font-extrabold text-red-900">
                  {formatNumber(listSummary.unmapped_listings)}
                </p>
                <button
                  type="button"
                  onClick={() => setListQuery((q) => ({ ...q, page: 1, status: "unmapped" }))}
                  className="mt-1 text-xs font-bold text-red-700 underline"
                >
                  {listQuery.source === "listing_master" ? "Filter missing/noise" : "Filter unmapped only"}
                </button>
              </div>
              <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4 shadow-xs">
                <p className="text-xs font-semibold uppercase text-blue-700">CHA Crosswalk Mapped</p>
                <p className="mt-1 text-2xl font-extrabold text-blue-900">
                  {formatNumber(listSummary.cha_mapped_listings)}
                </p>
                <p className="mt-1 text-xs font-semibold text-blue-700">
                  {listSummary.cha_coverage_percent}% ready for CHA
                </p>
              </div>
            </div>
          )}

          <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-xs">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setListQuery((q) => ({ ...q, page: 1, search: listSearchInput.trim() }));
              }}
              className="flex flex-wrap items-center gap-3"
            >
              <input
                type="text"
                aria-label="Search listing categories"
                value={listSearchInput}
                onChange={(e) => setListSearchInput(e.target.value)}
                placeholder="Search business category, subcategory, or CHA target..."
                className="min-w-[220px] flex-1 rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              />
              <select
                aria-label="Select listing data source"
                value={listQuery.source}
                onChange={(e) =>
                  setListQuery((q) => ({ ...q, page: 1, source: e.target.value }))
                }
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              >
                <option value="listing_master">Canonical Listing Master</option>
                <option value="item_data">Raw item_data (Legacy)</option>
              </select>
              <select
                aria-label="Group listing categories"
                value={listQuery.group_by}
                disabled={listQuery.source === "listing_master"}
                onChange={(e) =>
                  setListQuery((q) => ({ ...q, page: 1, group_by: e.target.value }))
                }
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm disabled:opacity-50"
              >
                <option value="category">Group by Category</option>
                <option value="subcategory">Group by Category + Subcategory</option>
              </select>
              <select
                aria-label="Filter listing mapping status"
                value={listQuery.status}
                onChange={(e) =>
                  setListQuery((q) => ({ ...q, page: 1, status: e.target.value }))
                }
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              >
                <option value="all">All Categories</option>
                <option value="cha_mapped">CHA Mapped</option>
                <option value="cha_unmapped">CHA Unmapped</option>
                <option value="unmapped">Unmapped Raw Category</option>
              </select>
              <select
                aria-label="Sort listing categories"
                value={`${listQuery.sort_by}:${listQuery.sort_dir}`}
                onChange={(e) => {
                  const [sb, sd] = e.target.value.split(":");
                  setListQuery((q) => ({ ...q, page: 1, sort_by: sb, sort_dir: sd }));
                }}
                className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
              >
                <option value="listing_count:desc">Count (High → Low)</option>
                <option value="listing_count:asc">Count (Low → High)</option>
                <option value="category_name:asc">Name (A → Z)</option>
              </select>
              <button
                type="submit"
                className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-bold text-white hover:bg-blue-700"
              >
                Apply
              </button>
            </form>

            {listError && (
              <div role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800">
                {listError}
              </div>
            )}

            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead>
                  <tr className="border-b border-blue-gray-100 bg-blue-gray-50/70 text-xs uppercase text-blue-gray-600">
                    <th className="px-3 py-2.5">Raw Category</th>
                    {listQuery.group_by === "subcategory" && <th className="px-3 py-2.5">Subcategory</th>}
                    <th className="px-3 py-2.5">Cleaned Name</th>
                    <th className="px-3 py-2.5">CHA Target Category</th>
                    <th className="px-3 py-2.5 text-right">Listings</th>
                    <th className="px-3 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-blue-gray-100">
                  {listLoading ? (
                    <tr>
                      <td colSpan={listQuery.group_by === "subcategory" ? 6 : 5} className="px-3 py-8 text-center text-blue-gray-500">
                        Loading listing category counts...
                      </td>
                    </tr>
                  ) : listItems.length === 0 ? (
                    <tr>
                      <td colSpan={listQuery.group_by === "subcategory" ? 6 : 5} className="px-3 py-8 text-center text-blue-gray-500">
                        No matching listing categories found.
                      </td>
                    </tr>
                  ) : (
                    listItems.map((row, idx) => (
                      <tr key={`${row.raw_category}-${row.sub_category}-${idx}`} className="hover:bg-blue-gray-50/40">
                        <td className="px-3 py-2.5 font-semibold text-blue-gray-800">{row.raw_category}</td>
                        {listQuery.group_by === "subcategory" && (
                          <td className="px-3 py-2.5 text-blue-gray-700">{row.sub_category || "—"}</td>
                        )}
                        <td className="px-3 py-2.5 text-blue-gray-700">{row.cleaned_category_name || "—"}</td>
                        <td className="px-3 py-2.5 text-blue-gray-700">
                          {row.cha_category_name
                            ? `${row.cha_category_name} (#${row.cha_category_id})`
                            : "—"}
                        </td>
                        <td className="px-3 py-2.5 text-right font-bold text-blue-gray-900">
                          {formatNumber(row.listing_count)}
                        </td>
                        <td className="px-3 py-2.5">
                          <StatusBadge status={row.status} />
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <div className="mt-4 flex items-center justify-between text-xs text-blue-gray-600">
              <span>
                Showing page {listPagination.page} of {listPagination.total_pages} ({formatNumber(listPagination.total)} rows)
              </span>
              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={listPagination.page <= 1}
                  onClick={() => setListQuery((q) => ({ ...q, page: Math.max(1, q.page - 1) }))}
                  className="rounded border border-blue-gray-200 px-3 py-1 font-semibold disabled:opacity-40"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={listPagination.page >= listPagination.total_pages}
                  onClick={() => setListQuery((q) => ({ ...q, page: q.page + 1 }))}
                  className="rounded border border-blue-gray-200 px-3 py-1 font-semibold disabled:opacity-40"
                >
                  Next
                </button>
              </div>
            </div>
          </div>
        </section>
      )}
    </div>
  );
}
