import { useCallback, useEffect, useMemo, useState } from "react";
import api from "../../configs/api";

const PAGE_SIZE = 25;

const CONTACT_ROWS = [
  { key: "CLEAN_FULL_CONTACT", label: "Master Clean (Full Contacts)", sub: "Valid phone + valid address" },
  { key: "PHONE_ONLY_MISSING_ADDR", label: "Missing Address (Phone Only)", sub: "Valid phone, address missing" },
  { key: "ADDR_ONLY_MISSING_PHONE", label: "Missing Phone (Address Only)", sub: "Valid address, phone missing" },
  { key: "MISSING_BOTH", label: "Missing Both Phone & Address", sub: "Needs full contact enrichment" },
];

const CATEGORY_COLS = [
  { key: "CHA_MAPPED", label: "CHA Mapped" },
  { key: "UNMAPPED_VALID_CAT", label: "Valid Unmapped" },
  { key: "MISSING_OR_NOISE", label: "Missing / Noise" },
];

const LOCATION_ROWS = [
  { key: "LOC_VERIFIED_COMPLETE", label: "Verified State + City + Area (Allowed)", sub: "Valid CHA state_id + city_id + area_id + location_id, zero conflicts" },
  { key: "LOC_MISSING_AREA", label: "Missing Area / CHA Area ID (Blocked)", sub: "City & state verified, but no matching CHA locality — blocked from sync" },
  { key: "LOC_CONFLICT_BLOCKED", label: "PIN / State Conflict (Blocked)", sub: "PIN belongs to another state — quarantined for review" },
  { key: "LOC_INCOMPLETE", label: "Missing City or State (Blocked)", sub: "Incomplete geography — blocked from linking or syncing" },
];

const PIN_COLS = [
  { key: "PIN_VERIFIED", label: "PIN Verified (India Post)" },
  { key: "PIN_UNVERIFIED", label: "6-Digit Unverified" },
  { key: "PIN_MISSING", label: "No PIN (NULL)" },
  { key: "PIN_CONFLICT_BLOCKED", label: "PIN Conflict" },
];

function fmt(n) {
  return Number(n || 0).toLocaleString("en-US");
}

function pct(part, total) {
  if (!total) return "0.0%";
  return `${((Number(part || 0) / Number(total)) * 100).toFixed(1)}%`;
}

function Badge({ text, tone = "slate" }) {
  const styles = {
    emerald: "border-emerald-200 bg-emerald-50 text-emerald-700",
    amber: "border-amber-200 bg-amber-50 text-amber-800",
    red: "border-red-200 bg-red-50 text-red-700",
    indigo: "border-indigo-200 bg-indigo-50 text-indigo-700",
    slate: "border-slate-200 bg-slate-100 text-slate-700",
  };
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-semibold ${styles[tone] || styles.slate}`}>
      {text}
    </span>
  );
}

function readinessTone(status) {
  if (status === "SYNC_READY_FULL") return "emerald";
  if (status === "READY_NO_IMAGE" || status === "MAP_CATEGORY_NEEDED") return "indigo";
  if (status === "ENRICH_CONTACTS_NEEDED") return "amber";
  return "red";
}

export default function DataReadinessMatrix() {
  const [activeTab, setActiveTab] = useState("matrix"); // matrix | listings | products | unmapped
  const [overview, setOverview] = useState(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState("");

  // Listings explorer state
  const [listItems, setListItems] = useState([]);
  const [listPagination, setListPagination] = useState({ page: 1, total_pages: 1, total: 0 });
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState("");
  const [listQuery, setListQuery] = useState({
    pool: "all",
    contact_segment: "",
    category_status: "",
    readiness_status: "",
    location_status: "",
    pin_status: "",
    source_pool: "",
    city: "",
    search: "",
    page: 1,
  });
  const [listSearchInput, setListSearchInput] = useState("");

  // Products explorer state
  const [prodItems, setProdItems] = useState([]);
  const [prodPagination, setProdPagination] = useState({ page: 1, total_pages: 1, total: 0 });
  const [prodLoading, setProdLoading] = useState(false);
  const [prodError, setProdError] = useState("");
  const [prodQuery, setProdQuery] = useState({
    marketplace: "all",
    quality_segment: "",
    category_status: "",
    affiliate_status: "",
    readiness_status: "",
    search: "",
    page: 1,
  });
  const [prodSearchInput, setProdSearchInput] = useState("");

  // Unmapped categories state
  const [unmappedData, setUnmappedData] = useState({ unmapped_listing_categories: [], unmapped_product_categories: [] });
  const [unmappedLoading, setUnmappedLoading] = useState(false);

  const loadOverview = useCallback(async () => {
    setOverviewLoading(true);
    setOverviewError("");
    try {
      const res = await api.get("/readiness-matrix/overview");
      setOverview(res?.data?.data || null);
    } catch (err) {
      setOverviewError(err?.response?.data?.message || err?.message || "Failed to load readiness matrix overview.");
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  const loadListings = useCallback(async (q) => {
    setListLoading(true);
    setListError("");
    try {
      const params = { page: q.page, limit: PAGE_SIZE, pool: q.pool };
      if (q.contact_segment) params.contact_segment = q.contact_segment;
      if (q.category_status) params.category_status = q.category_status;
      if (q.readiness_status) params.readiness_status = q.readiness_status;
      if (q.location_status) params.location_status = q.location_status;
      if (q.pin_status) params.pin_status = q.pin_status;
      if (q.source_pool) params.source_pool = q.source_pool;
      if (q.city) params.city = q.city;
      if (q.search) params.search = q.search;
      const res = await api.get("/readiness-matrix/listings", { params });
      const payload = res?.data?.data || {};
      setListItems(payload.items || []);
      setListPagination(payload.pagination || { page: 1, total_pages: 1, total: 0 });
    } catch (err) {
      setListError(err?.response?.data?.message || err?.message || "Failed to load listing master records.");
    } finally {
      setListLoading(false);
    }
  }, []);

  const loadProducts = useCallback(async (q) => {
    setProdLoading(true);
    setProdError("");
    try {
      const params = { page: q.page, limit: PAGE_SIZE };
      if (q.marketplace && q.marketplace !== "all") params.marketplace = q.marketplace;
      if (q.quality_segment) params.quality_segment = q.quality_segment;
      if (q.category_status) params.category_status = q.category_status;
      if (q.affiliate_status) params.affiliate_status = q.affiliate_status;
      if (q.readiness_status) params.readiness_status = q.readiness_status;
      if (q.search) params.search = q.search;
      const res = await api.get("/readiness-matrix/products", { params });
      const payload = res?.data?.data || {};
      setProdItems(payload.items || []);
      setProdPagination(payload.pagination || { page: 1, total_pages: 1, total: 0 });
    } catch (err) {
      setProdError(err?.response?.data?.message || err?.message || "Failed to load product preparation records.");
    } finally {
      setProdLoading(false);
    }
  }, []);

  const loadUnmapped = useCallback(async () => {
    setUnmappedLoading(true);
    try {
      const res = await api.get("/readiness-matrix/unmapped-categories", { params: { limit: 30 } });
      setUnmappedData(res?.data?.data || { unmapped_listing_categories: [], unmapped_product_categories: [] });
    } catch {
      // handled cleanly with empty lists
    } finally {
      setUnmappedLoading(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    if (activeTab === "listings") loadListings(listQuery);
  }, [activeTab, listQuery, loadListings]);

  useEffect(() => {
    if (activeTab === "products") loadProducts(prodQuery);
  }, [activeTab, prodQuery, loadProducts]);

  useEffect(() => {
    if (activeTab === "unmapped") loadUnmapped();
  }, [activeTab, loadUnmapped]);

  const listingMatrixLookup = useMemo(() => {
    const map = {};
    for (const cell of overview?.listing_matrix_cells || []) {
      const k = `${cell.contact_segment}__${cell.category_status}`;
      map[k] = (map[k] || 0) + Number(cell.count || 0);
    }
    return map;
  }, [overview]);

  const locationMatrixLookup = useMemo(() => {
    const map = {};
    const syncReadyByLoc = {};
    const catCleanByLoc = {};
    for (const cell of overview?.listing_location_matrix || []) {
      const k = `${cell.location_status}__${cell.pin_status}`;
      map[k] = (map[k] || 0) + Number(cell.total || 0);
      syncReadyByLoc[cell.location_status] = (syncReadyByLoc[cell.location_status] || 0) + Number(cell.sync_ready || 0);
      catCleanByLoc[cell.location_status] = (catCleanByLoc[cell.location_status] || 0) + Number(cell.cat_clean || 0);
    }
    return { map, syncReadyByLoc, catCleanByLoc };
  }, [overview]);

  const openListingCell = (contactSeg, catStatus = "") => {
    setListQuery((prev) => ({
      ...prev,
      pool: contactSeg === "CLEAN_FULL_CONTACT" ? "clean" : contactSeg ? "missing_contacts" : "all",
      contact_segment: contactSeg,
      category_status: catStatus,
      readiness_status: "",
      location_status: "",
      pin_status: "",
      page: 1,
    }));
    setActiveTab("listings");
  };

  const openLocationCell = (locStatus, pinStatus = "") => {
    setListQuery((prev) => ({
      ...prev,
      pool: "all",
      contact_segment: "",
      category_status: "",
      readiness_status: "",
      location_status: locStatus,
      pin_status: pinStatus,
      page: 1,
    }));
    setActiveTab("listings");
  };

  const openProductFilter = (marketplace, filters = {}) => {
    setProdQuery((prev) => ({
      ...prev,
      marketplace: marketplace || "all",
      quality_segment: filters.quality_segment || "",
      category_status: filters.category_status || "",
      readiness_status: filters.readiness_status || "",
      affiliate_status: filters.affiliate_status || "",
      page: 1,
    }));
    setActiveTab("products");
  };

  const exportListingsCsvUrl = useMemo(() => {
    const sp = new URLSearchParams({ pool: listQuery.pool || "all", limit: "25000" });
    if (listQuery.contact_segment) sp.set("contact_segment", listQuery.contact_segment);
    if (listQuery.category_status) sp.set("category_status", listQuery.category_status);
    if (listQuery.readiness_status) sp.set("readiness_status", listQuery.readiness_status);
    if (listQuery.location_status) sp.set("location_status", listQuery.location_status);
    if (listQuery.pin_status) sp.set("pin_status", listQuery.pin_status);
    if (listQuery.source_pool) sp.set("source_pool", listQuery.source_pool);
    if (listQuery.city) sp.set("city", listQuery.city);
    if (listQuery.search) sp.set("search", listQuery.search);
    const base = import.meta.env.VITE_API_URL ? `${import.meta.env.VITE_API_URL}/api` : "/api";
    return `${base}/readiness-matrix/listings/export?${sp.toString()}`;
  }, [listQuery]);

  const ls = overview?.listing_summary || {};
  const ps = overview?.product_summary || {};

  return (
    <div className="p-6 space-y-6">
      {/* Local-Only Banner */}
      <div className="rounded-xl border border-amber-200 bg-amber-50 px-5 py-4 flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div>
          <div className="text-sm font-bold text-amber-900">
            LOCAL PREPARATION MATRIX ONLY — ZERO SYNC TO CITYHANGAROUND EXECUTED
          </div>
          <p className="text-xs text-amber-800 mt-0.5">
            Canonical deduplicated Listing Master (clean vs. missing contacts) and Product Master preparation in local PostgreSQL (`testpostgrey`).
          </p>
        </div>
        <button
          type="button"
          onClick={loadOverview}
          className="rounded-lg bg-amber-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-amber-800 self-start md:self-auto"
        >
          Refresh Matrix
        </button>
      </div>

      {overviewError && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {overviewError}
        </div>
      )}

      {/* KPI Cards */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">Canonical Listing Master</div>
          <div className="mt-1 text-2xl font-bold text-slate-900">
            {overviewLoading ? "…" : fmt(ls.canonical_listing_master)}
          </div>
          <div className="mt-1 text-xs text-slate-600">
            From {fmt(ls.raw_combined)} raw rows ({fmt(ls.duplicates_collapsed)} duplicates merged)
          </div>
        </div>

        <div className="rounded-xl border border-emerald-200 bg-emerald-50/40 p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-emerald-700">Master Clean (Full Contacts)</div>
          <div className="mt-1 text-2xl font-bold text-emerald-900">
            {overviewLoading ? "…" : fmt(ls.master_clean_contacts)}
          </div>
          <div className="mt-1 text-xs text-emerald-700">
            {pct(ls.master_clean_contacts, ls.canonical_listing_master)} of master • {fmt(ls.sync_ready_full)} Sync-Ready
            {ls.sync_ready_unsynced != null && ` (${fmt(ls.sync_ready_unsynced)} Unsynced Now)`}
            {ls.loc_missing_area_blocked != null && ` • ${fmt(ls.loc_missing_area_blocked)} No-Area Blocked`}
          </div>
        </div>

        <div className="rounded-xl border border-amber-200 bg-amber-50/40 p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-amber-800">Master Missing Contacts</div>
          <div className="mt-1 text-2xl font-bold text-amber-900">
            {overviewLoading ? "…" : fmt(ls.master_missing_contacts)}
          </div>
          <div className="mt-1 text-xs text-amber-800">
            {pct(ls.master_missing_contacts, ls.canonical_listing_master)} needing phone and/or address enrichment
          </div>
        </div>

        <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 shadow-sm">
          <div className="text-xs font-semibold uppercase tracking-wide text-indigo-700">Product Master Prep</div>
          <div className="mt-1 text-2xl font-bold text-indigo-900">
            {overviewLoading ? "…" : fmt(ps.total_products)}
          </div>
          <div className="mt-1 text-xs text-indigo-700">
            {fmt(ps.cha_category_mapped)} CHA mapped ({pct(ps.cha_category_mapped, ps.total_products)}) • {fmt(ps.sync_ready_full)} Sync-Ready
            {ps.unsynced_ready_bridged != null && ` (${fmt(ps.unsynced_ready_bridged)} Bridged & Unsynced)`}
          </div>
        </div>
      </div>

      {/* Navigation Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-3">
        {[
          { id: "matrix", label: "Readiness Matrices" },
          { id: "listings", label: "Listing Master (Clean & Missing Contacts)" },
          { id: "products", label: "Product Master Queue" },
          { id: "unmapped", label: "Remaining Unmapped Categories" },
        ].map((tab) => (
          <button
            key={tab.id}
            type="button"
            onClick={() => setActiveTab(tab.id)}
            className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
              activeTab === tab.id
                ? "bg-slate-900 text-white shadow-sm"
                : "bg-white text-slate-700 border border-slate-200 hover:bg-slate-50"
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {/* TAB 1: DUAL MATRICES */}
      {activeTab === "matrix" && (
        <div className="space-y-6">
          {/* Listing Contact x Category Matrix */}
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-bold text-slate-900">
                  1. Listing Master Matrix (Contact Completeness × CHA Category Status)
                </h2>
                <p className="text-xs text-slate-500">
                  Click any cell to inspect cleaned rows or export missing-contact lists. Sources enriched across `master_table` ({fmt(ls.pool_master_only)}), `item_data` ({fmt(ls.pool_item_only)}), and merged matches ({fmt(ls.pool_both_enriched)}).
                </p>
              </div>
              <span className="text-xs font-semibold text-slate-600">
                CHA Category Coverage: {pct(ls.cha_category_mapped, ls.canonical_listing_master)}
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead className="bg-slate-50 text-left text-xs uppercase text-slate-600">
                  <tr>
                    <th className="px-4 py-3">Contact Segment</th>
                    {CATEGORY_COLS.map((c) => (
                      <th key={c.key} className="px-4 py-3 text-right">{c.label}</th>
                    ))}
                    <th className="px-4 py-3 text-right">Row Total</th>
                    <th className="px-4 py-3 text-right">% Share</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {CONTACT_ROWS.map((row) => {
                    const rowTotal = CATEGORY_COLS.reduce(
                      (acc, col) => acc + (listingMatrixLookup[`${row.key}__${col.key}`] || 0),
                      0
                    );
                    return (
                      <tr key={row.key} className="hover:bg-slate-50">
                        <td className="px-4 py-3">
                          <div className="font-semibold text-slate-900">{row.label}</div>
                          <div className="text-xs text-slate-500">{row.sub}</div>
                        </td>
                        {CATEGORY_COLS.map((col) => {
                          const val = listingMatrixLookup[`${row.key}__${col.key}`] || 0;
                          return (
                            <td key={col.key} className="px-4 py-3 text-right">
                              <button
                                type="button"
                                onClick={() => openListingCell(row.key, col.key)}
                                className="font-semibold text-indigo-700 hover:underline"
                              >
                                {fmt(val)}
                              </button>
                            </td>
                          );
                        })}
                        <td className="px-4 py-3 text-right font-bold text-slate-900">
                          <button
                            type="button"
                            onClick={() => openListingCell(row.key, "")}
                            className="hover:underline"
                          >
                            {fmt(rowTotal)}
                          </button>
                        </td>
                        <td className="px-4 py-3 text-right text-slate-600">
                          {pct(rowTotal, ls.canonical_listing_master)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* Location Gate x PIN Verification Matrix */}
          {(overview?.listing_location_matrix || []).length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
              <div className="px-5 py-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-base font-bold text-slate-900">
                    1B. Location &amp; PIN Gate Matrix (Area Completeness × India Post PIN Verification)
                  </h2>
                  <p className="text-xs text-slate-500">
                    Zero-NA Enforced • Unsynced Sync-Ready Now: <strong>{fmt(ls.sync_ready_unsynced)}</strong> ({fmt(ls.sync_ready_unsynced_with_pin)} with India-Post-verified 6-digit PIN). Missing-area &amp; conflict rows stay strictly blocked.
                  </p>
                </div>
                <span className="text-xs font-semibold text-emerald-700">
                  Location Verified: {pct(ls.loc_verified_complete, ls.canonical_listing_master)}
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-full text-sm">
                  <thead className="bg-slate-50 text-left text-xs uppercase text-slate-600">
                    <tr>
                      <th className="px-4 py-3">Location Gate Status</th>
                      {PIN_COLS.map((c) => (
                        <th key={c.key} className="px-4 py-3 text-right">{c.label}</th>
                      ))}
                      <th className="px-4 py-3 text-right">Sync-Ready Full</th>
                      <th className="px-4 py-3 text-right">Row Total</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {LOCATION_ROWS.map((row) => {
                      const rowTotal = PIN_COLS.reduce(
                        (acc, col) => acc + (locationMatrixLookup.map[`${row.key}__${col.key}`] || 0),
                        0
                      );
                      const readyCnt = locationMatrixLookup.syncReadyByLoc[row.key] || 0;
                      return (
                        <tr key={row.key} className="hover:bg-slate-50">
                          <td className="px-4 py-3">
                            <div className="font-semibold text-slate-900">{row.label}</div>
                            <div className="text-xs text-slate-500">{row.sub}</div>
                          </td>
                          {PIN_COLS.map((col) => {
                            const val = locationMatrixLookup.map[`${row.key}__${col.key}`] || 0;
                            return (
                              <td key={col.key} className="px-4 py-3 text-right">
                                <button
                                  type="button"
                                  onClick={() => openLocationCell(row.key, col.key)}
                                  className="font-semibold text-indigo-700 hover:underline"
                                >
                                  {fmt(val)}
                                </button>
                              </td>
                            );
                          })}
                          <td className="px-4 py-3 text-right font-bold text-emerald-700">
                            {fmt(readyCnt)}
                          </td>
                          <td className="px-4 py-3 text-right font-bold text-slate-900">
                            <button
                              type="button"
                              onClick={() => openLocationCell(row.key, "")}
                              className="hover:underline"
                            >
                              {fmt(rowTotal)}
                            </button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Product Marketplace Matrix */}
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="px-5 py-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-base font-bold text-slate-900">
                  2. Product Master Matrix (Marketplace × Quality × CHA Category × Affiliate)
                </h2>
                <p className="text-xs text-slate-500">
                  Shows exact readiness across all 8 marketplaces (`product_master_prep` + `product_master_offer`). Click any marketplace to filter queue.
                </p>
              </div>
              <span className="text-xs font-semibold text-slate-600">
                Affiliate Converted: {fmt(ps.affiliate_converted)} ({pct(ps.affiliate_converted, ps.total_products)})
              </span>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full text-sm">
                <thead className="bg-slate-50 text-left text-xs uppercase text-slate-600">
                  <tr>
                    <th className="px-4 py-3">Marketplace</th>
                    <th className="px-4 py-3 text-right">Total Products</th>
                    <th className="px-4 py-3 text-right">Clean Complete</th>
                    <th className="px-4 py-3 text-right">Missing Image</th>
                    <th className="px-4 py-3 text-right">Missing / Zero Price</th>
                    <th className="px-4 py-3 text-right">CHA Mapped</th>
                    <th className="px-4 py-3 text-right">Affiliate Converted</th>
                    <th className="px-4 py-3 text-right">Sync-Ready Full</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(overview?.product_marketplace_matrix || []).map((mp) => (
                    <tr key={mp.marketplace_name} className="hover:bg-slate-50">
                      <td className="px-4 py-3 font-semibold text-slate-900">
                        <button
                          type="button"
                          onClick={() => openProductFilter(mp.marketplace_name)}
                          className="text-indigo-700 hover:underline"
                        >
                          {mp.marketplace_name}
                        </button>
                      </td>
                      <td className="px-4 py-3 text-right font-semibold">{fmt(mp.total)}</td>
                      <td className="px-4 py-3 text-right text-emerald-700">{fmt(mp.clean_complete)}</td>
                      <td className="px-4 py-3 text-right text-amber-700">{fmt(mp.missing_image)}</td>
                      <td className="px-4 py-3 text-right text-red-700">{fmt(mp.missing_price_or_data)}</td>
                      <td className="px-4 py-3 text-right text-indigo-700">
                        {fmt(mp.cha_mapped)} <span className="text-xs text-slate-500">({pct(mp.cha_mapped, mp.total)})</span>
                      </td>
                      <td className="px-4 py-3 text-right">{fmt(mp.affiliate_converted)}</td>
                      <td className="px-4 py-3 text-right font-bold text-emerald-800">{fmt(mp.sync_ready_full)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: LISTING MASTER EXPLORER */}
      {activeTab === "listings" && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-4 flex flex-wrap items-center gap-3">
            {[
              { id: "all", label: "All Listing Master" },
              { id: "clean", label: "Master Clean Contacts" },
              { id: "missing_contacts", label: "Master Missing Contacts" },
            ].map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() =>
                  setListQuery((prev) => ({
                    ...prev,
                    pool: p.id,
                    contact_segment: "",
                    page: 1,
                  }))
                }
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                  listQuery.pool === p.id
                    ? "bg-indigo-600 text-white"
                    : "border border-slate-200 bg-slate-50 text-slate-700"
                }`}
              >
                {p.label}
              </button>
            ))}

            <select
              value={listQuery.category_status}
              onChange={(e) => setListQuery((prev) => ({ ...prev, category_status: e.target.value, page: 1 }))}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
            >
              <option value="">All Category Statuses</option>
              <option value="CHA_MAPPED">CHA Mapped</option>
              <option value="UNMAPPED_VALID_CAT">Valid Unmapped</option>
              <option value="MISSING_OR_NOISE">Missing / Noise</option>
            </select>

            <select
              value={listQuery.readiness_status}
              onChange={(e) => setListQuery((prev) => ({ ...prev, readiness_status: e.target.value, page: 1 }))}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
            >
              <option value="">All Readiness Gates</option>
              <option value="SYNC_READY_FULL">Sync-Ready Full (Loc + Area + Cat + Contacts)</option>
              <option value="ENRICH_LOCATION_NEEDED">Blocked: Location / Area Needed</option>
              <option value="ENRICH_CONTACTS_NEEDED">Enrich Contacts Needed</option>
              <option value="MAP_CATEGORY_NEEDED">Map Category Needed</option>
              <option value="NEEDS_BOTH">Needs Both</option>
              <option value="NOISE_SKIP">Noise / Skip</option>
            </select>

            <input
              type="text"
              value={listSearchInput}
              onChange={(e) => setListSearchInput(e.target.value)}
              placeholder="Search business, category, phone…"
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs min-w-[220px]"
            />
            <button
              type="button"
              onClick={() => setListQuery((prev) => ({ ...prev, search: listSearchInput, page: 1 }))}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white"
            >
              Search
            </button>

            <a
              href={exportListingsCsvUrl}
              className="ml-auto rounded-lg border border-emerald-300 bg-emerald-50 px-3 py-1.5 text-xs font-semibold text-emerald-800 hover:bg-emerald-100"
            >
              Export CSV
            </a>
          </div>

          {listError && (
            <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-2 text-xs text-red-700">{listError}</div>
          )}

          <div className="rounded-xl border border-slate-200 bg-white overflow-x-auto shadow-sm">
            <table className="min-w-full text-xs">
              <thead className="bg-slate-50 text-left uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-3">Business & City</th>
                  <th className="px-3 py-3">Cleaned Phone</th>
                  <th className="px-3 py-3">Cleaned Address</th>
                  <th className="px-3 py-3">Category → CHA Target</th>
                  <th className="px-3 py-3">Sources</th>
                  <th className="px-3 py-3">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {listLoading ? (
                  <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-500">Loading Listing Master rows…</td></tr>
                ) : listItems.length === 0 ? (
                  <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-500">No records match the current filters.</td></tr>
                ) : (
                  listItems.map((it) => (
                    <tr key={it.master_listing_id} className="hover:bg-slate-50">
                      <td className="px-3 py-2.5">
                        <div className="font-semibold text-slate-900">{it.business_name}</div>
                        <div className="text-slate-500">{it.city || "—"}, {it.state || "—"}</div>
                      </td>
                      <td className="px-3 py-2.5 font-mono text-slate-800">{it.cleaned_phone || <span className="text-red-600">Missing</span>}</td>
                      <td className="px-3 py-2.5 max-w-xs truncate text-slate-700">{it.cleaned_address || <span className="text-amber-700">Missing</span>}</td>
                      <td className="px-3 py-2.5">
                        <div className="text-slate-600">{it.cleaned_category || "—"}</div>
                        <div className="font-semibold text-indigo-700">{it.cha_category_name || "Unmapped"}</div>
                      </td>
                      <td className="px-3 py-2.5 text-slate-600">
                        {it.source_pools} ({it.merged_row_count}x)
                      </td>
                      <td className="px-3 py-2.5 space-y-1">
                        <div><Badge text={it.readiness_status} tone={readinessTone(it.readiness_status)} /></div>
                        <div className="text-[11px] text-slate-500">{it.contact_segment}</div>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between text-xs text-slate-600">
            <span>Showing page {listPagination.page} of {listPagination.total_pages} ({fmt(listPagination.total)} matching listings)</span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={listPagination.page <= 1}
                onClick={() => setListQuery((p) => ({ ...p, page: Math.max(1, p.page - 1) }))}
                className="rounded border px-3 py-1 disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={listPagination.page >= listPagination.total_pages}
                onClick={() => setListQuery((p) => ({ ...p, page: p.page + 1 }))}
                className="rounded border px-3 py-1 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 3: PRODUCT MASTER QUEUE */}
      {activeTab === "products" && (
        <div className="space-y-4">
          <div className="rounded-xl border border-slate-200 bg-white p-4 flex flex-wrap items-center gap-3">
            <select
              value={prodQuery.marketplace}
              onChange={(e) => setProdQuery((p) => ({ ...p, marketplace: e.target.value, page: 1 }))}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
            >
              <option value="all">All Marketplaces</option>
              {["Amazon", "JioMart", "IndiaMART", "BigBasket", "Flipkart", "DMart", "Blinkit", "Zepto"].map((m) => (
                <option key={m} value={m}>{m}</option>
              ))}
            </select>

            <select
              value={prodQuery.quality_segment}
              onChange={(e) => setProdQuery((p) => ({ ...p, quality_segment: e.target.value, page: 1 }))}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
            >
              <option value="">All Quality Segments</option>
              <option value="CLEAN_COMPLETE">Clean Complete</option>
              <option value="MISSING_IMAGE_ONLY">Missing Image Only</option>
              <option value="MISSING_OR_ZERO_PRICE">Missing / Zero Price</option>
              <option value="MISSING_MULTIPLE">Missing Multiple</option>
            </select>

            <select
              value={prodQuery.readiness_status}
              onChange={(e) => setProdQuery((p) => ({ ...p, readiness_status: e.target.value, page: 1 }))}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
            >
              <option value="">All Readiness</option>
              <option value="SYNC_READY_FULL">Sync-Ready Full</option>
              <option value="READY_NO_IMAGE">Ready (No Image)</option>
              <option value="MAP_CATEGORY_NEEDED">Map Category Needed</option>
              <option value="FIX_PRICE_OR_DATA">Fix Price / Data</option>
            </select>

            <select
              value={listQuery.readiness_status}
              onChange={(e) => setListQuery((prev) => ({ ...prev, readiness_status: e.target.value, page: 1 }))}
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs"
            >
              <option value="">All Readiness Gates</option>
              <option value="SYNC_READY_FULL">Sync-Ready Full (Loc + Area + Cat + Contacts)</option>
              <option value="ENRICH_LOCATION_NEEDED">Blocked: Location / Area Needed</option>
              <option value="ENRICH_CONTACTS_NEEDED">Enrich Contacts Needed</option>
              <option value="MAP_CATEGORY_NEEDED">Map Category Needed</option>
              <option value="NEEDS_BOTH">Needs Both</option>
              <option value="NOISE_SKIP">Noise / Skip</option>
            </select>

            <input
              type="text"
              value={prodSearchInput}
              onChange={(e) => setProdSearchInput(e.target.value)}
              placeholder="Search product, ASIN, category…"
              className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs min-w-[220px]"
            />
            <button
              type="button"
              onClick={() => setProdQuery((p) => ({ ...p, search: prodSearchInput, page: 1 }))}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white"
            >
              Search
            </button>
          </div>

          {prodError && (
            <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-2 text-xs text-red-700">{prodError}</div>
          )}

          <div className="rounded-xl border border-slate-200 bg-white overflow-x-auto shadow-sm">
            <table className="min-w-full text-xs">
              <thead className="bg-slate-50 text-left uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-3">Product & ASIN</th>
                  <th className="px-3 py-3">Marketplace</th>
                  <th className="px-3 py-3 text-right">Price</th>
                  <th className="px-3 py-3">Image</th>
                  <th className="px-3 py-3">PCM Path → CHA Category</th>
                  <th className="px-3 py-3">Affiliate</th>
                  <th className="px-3 py-3">Readiness</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {prodLoading ? (
                  <tr><td colSpan={7} className="px-4 py-6 text-center text-slate-500">Loading product readiness rows…</td></tr>
                ) : prodItems.length === 0 ? (
                  <tr><td colSpan={7} className="px-4 py-6 text-center text-slate-500">No products match the filters.</td></tr>
                ) : (
                  prodItems.map((it) => (
                    <tr key={it.product_id} className="hover:bg-slate-50">
                      <td className="px-3 py-2.5 max-w-sm">
                        <div className="font-semibold text-slate-900 truncate">{it.product_name}</div>
                        <div className="text-slate-500">{it.asin || "—"} • {it.brand || "—"}</div>
                      </td>
                      <td className="px-3 py-2.5 font-semibold">{it.marketplace_name}</td>
                      <td className="px-3 py-2.5 text-right">{it.price != null ? `₹${it.price}` : "—"}</td>
                      <td className="px-3 py-2.5">{it.img_url ? <Badge text="Present" tone="emerald" /> : <Badge text="Missing" tone="amber" />}</td>
                      <td className="px-3 py-2.5 max-w-xs">
                        <div className="text-slate-500 truncate">{it.pcm_category_path || "—"}</div>
                        <div className="font-semibold text-indigo-700">{it.cha_product_category_name || "Unmapped"}</div>
                      </td>
                      <td className="px-3 py-2.5">{it.affiliate_status}</td>
                      <td className="px-3 py-2.5"><Badge text={it.readiness_status} tone={readinessTone(it.readiness_status)} /></td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between text-xs text-slate-600">
            <span>Showing page {prodPagination.page} of {prodPagination.total_pages} ({fmt(prodPagination.total)} matching products)</span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={prodPagination.page <= 1}
                onClick={() => setProdQuery((p) => ({ ...p, page: Math.max(1, p.page - 1) }))}
                className="rounded border px-3 py-1 disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={prodPagination.page >= prodPagination.total_pages}
                onClick={() => setProdQuery((p) => ({ ...p, page: p.page + 1 }))}
                className="rounded border px-3 py-1 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: REMAINING UNMAPPED CATEGORIES */}
      {activeTab === "unmapped" && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-200 font-bold text-sm text-slate-900">
              Top Remaining Unmapped / Noise Listing Categories
            </div>
            <table className="min-w-full text-xs">
              <thead className="bg-slate-50 text-left uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-2">Category</th>
                  <th className="px-3 py-2">Type</th>
                  <th className="px-3 py-2 text-right">Raw Rows</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {unmappedLoading ? (
                  <tr><td colSpan={3} className="px-3 py-4 text-center text-slate-500">Loading…</td></tr>
                ) : (unmappedData.unmapped_listing_categories || []).map((u, idx) => (
                  <tr key={idx}>
                    <td className="px-3 py-2 text-slate-800">{u.cleaned_category || u.raw_category}</td>
                    <td className="px-3 py-2"><Badge text={u.match_type} tone={u.match_type === "NOISE_TAG" ? "amber" : "red"} /></td>
                    <td className="px-3 py-2 text-right font-semibold">{fmt(u.item_count)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="px-4 py-3 border-b border-slate-200 font-bold text-sm text-slate-900">
              Top Remaining Unmapped Product Categories
            </div>
            <table className="min-w-full text-xs">
              <thead className="bg-slate-50 text-left uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-2">Marketplace</th>
                  <th className="px-3 py-2">Category Path</th>
                  <th className="px-3 py-2 text-right">Products</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {unmappedLoading ? (
                  <tr><td colSpan={3} className="px-3 py-4 text-center text-slate-500">Loading…</td></tr>
                ) : (unmappedData.unmapped_product_categories || []).map((u) => (
                  <tr key={u.pcm_id}>
                    <td className="px-3 py-2 font-semibold">{u.marketplace_name}</td>
                    <td className="px-3 py-2 text-slate-800">{u.category_path}</td>
                    <td className="px-3 py-2 text-right font-semibold">{fmt(u.product_count)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
