
import React, { useEffect, useState } from "react";
import api from "../../configs/api";

const STATUS_OPTIONS = [
  "pending",
  "matched",
  "manual_review",
  "rejected",
];

const inputClass =
  "w-full rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-800 px-3 py-2 text-sm text-gray-900 dark:text-gray-100 focus:outline-none focus:ring-2 focus:ring-blue-500";

const buttonClass =
  "rounded-lg px-4 py-2 text-sm font-medium disabled:opacity-50 disabled:cursor-not-allowed";

export default function ProductCategoryAlignment() {
  const [categories, setCategories] = useState([]);
  const [hbdQuery, setHbdQuery] = useState("");
  const [hbdSearch, setHbdSearch] = useState("");
  const [marketplaceFilter, setMarketplaceFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [marketplaces, setMarketplaces] = useState([]);
  const [suggestions, setSuggestions] = useState([]);
  const [needsReview, setNeedsReview] = useState(false);
  const [conflict, setConflict] = useState(null);
  const [syncStats, setSyncStats] = useState(null);
  const [autoMapPreview, setAutoMapPreview] = useState(null);
  const [autoMapping, setAutoMapping] = useState(false);
  const [offset, setOffset] = useState(0);
  const [hasNext, setHasNext] = useState(false);
  const [selectedHbd, setSelectedHbd] = useState(null);

  const [chaQuery, setChaQuery] = useState("");
  const [chaCategories, setChaCategories] = useState([]);
  const [selectedCha, setSelectedCha] = useState(null);

  const [status, setStatus] = useState("pending");
  const [matchType, setMatchType] = useState("manual");
  const [confidence, setConfidence] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [notes, setNotes] = useState("");

  const [loadingHbd, setLoadingHbd] = useState(false);
  const [loadingCha, setLoadingCha] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [history, setHistory] = useState([]);
  const [loadingHistory, setLoadingHistory] = useState(false);

  const PAGE_SIZE = 100;

  async function loadHbdCategories(
    search = hbdSearch,
    pageOffset = 0,
    marketplace = marketplaceFilter,
    statusVal = statusFilter
  ) {
    setLoadingHbd(true);
    setError("");
    setMessage("");

    try {
      const response = await api.get("/hbd-cha-alignment/categories", {
        params: {
          q: search || undefined,
          marketplace: marketplace || undefined,
          status: statusVal || undefined,
          limit: PAGE_SIZE,
          offset: pageOffset,
        },
      });

      const rows = response.data?.data || [];
      setCategories(rows);
      if (Array.isArray(response.data?.marketplaces)) {
        setMarketplaces(response.data.marketplaces);
      }
      setHasNext(rows.length === PAGE_SIZE);
      setOffset(pageOffset);

      if (selectedHbd) {
        const updated = rows.find(
          (item) => item.id === selectedHbd.id
        );
        if (updated) setSelectedHbd(updated);
      }
    } catch (err) {
      setError(
        err.response?.data?.error ||
          err.response?.data?.message ||
          "Could not load HBD categories. Check authentication and backend."
      );
      setCategories([]);
      setHasNext(false);
    } finally {
      setLoadingHbd(false);
    }
  }

  const loadSyncStats = () => {
    api
      .get("/hbd-cha-alignment/sync-check")
      .then((res) => setSyncStats(res.data || null))
      .catch(() => {});
  };

  useEffect(() => {
    loadHbdCategories("", 0);
    loadSyncStats();
  }, []);

  async function runAutoMap(dryRun = true) {
    setAutoMapping(true);
    setError("");
    setMessage("");
    try {
      const res = await api.post("/hbd-cha-alignment/auto-map", {
        dry_run: dryRun,
      });
      if (dryRun) {
        setAutoMapPreview(res.data || null);
      } else {
        setAutoMapPreview(null);
        setMessage(
          `Auto-mapped ${res.data?.applied_count || 0} unambiguous categories. Remaining unmapped: ${res.data?.remaining_unmapped ?? 0}.`
        );
        await loadHbdCategories(hbdSearch, offset, marketplaceFilter, statusFilter);
        loadSyncStats();
      }
    } catch (err) {
      setError(
        err.response?.data?.error ||
          "Could not run category auto-mapping."
      );
    } finally {
      setAutoMapping(false);
    }
  }

  async function searchChaCategories() {
    if (!chaQuery.trim()) {
      setError("Enter a CHA category name or path to search.");
      return;
    }

    setLoadingCha(true);
    setError("");
    setMessage("");
    setChaCategories([]);
    setSelectedCha(null);

    try {
      const response = await api.get(
        "/hbd-cha-alignment/cha-categories",
        { params: { q: chaQuery.trim() } }
      );

      setChaCategories(response.data?.data || []);

      if (!response.data?.data?.length) {
        setMessage("No CHA categories found for this search.");
      }
    } catch (err) {
      setError(
        err.response?.data?.error ||
          err.response?.data?.message ||
          "Could not search CHA categories."
      );
    } finally {
      setLoadingCha(false);
    }
  }
    async function loadHistory(hbdId) {
    setLoadingHistory(true);
    setHistory([]);

    try {
      const response = await api.get(
        `/hbd-cha-alignment/history/${hbdId}`
      );

      setHistory(response.data?.data || []);
    } catch (err) {
      setHistory([]);
      setError(
        err.response?.data?.error ||
          "Could not load alignment history."
      );
    } finally {
      setLoadingHistory(false);
    }
  }

 function selectHbdCategory(category) {
  setSelectedHbd(category);

  loadHistory(category.id);
  setSelectedCha(null);
  setChaCategories([]);
  setChaQuery("");
  setSuggestions([]);
  setNeedsReview(false);
  setConflict(null);
  api
    .get(`/hbd-cha-alignment/suggest/${category.id}`)
    .then((res) => {
      setSuggestions(res.data?.candidates || []);
      setNeedsReview(Boolean(res.data?.needs_review));
    })
    .catch(() => {
      setSuggestions([]);
    });

  setStatus(category.alignment_status || "pending");
  setMatchType(category.match_type || "manual");
  setConfidence(
    category.confidence_score == null
      ? ""
      : String(category.confidence_score)
  );
  setReviewer(category.reviewed_by || "");
  setNotes(category.notes || "");
  setMessage("");
  setError("");
}
  function selectExistingCha(category) {
    setSelectedCha(category);
    setStatus("matched");
    setMatchType("manual");
  }

  async function saveAlignment() {
    if (!selectedHbd) {
      setError("Select an HBD category first.");
      return;
    }

    if (
      (status === "matched" || status === "manual_review") &&
      !selectedCha
    ) {
      setError("Select a CHA category before saving this status.");
      return;
    }

    if (
      confidence !== "" &&
      (!Number.isFinite(Number(confidence)) ||
        Number(confidence) < 0 ||
        Number(confidence) > 100)
    ) {
      setError("Confidence must be a number between 0 and 100.");
      return;
    }

    setSaving(true);
    setError("");
    setMessage("");
    setConflict(null);

    try {
      const payload = {
        hbd_product_category_id: selectedHbd.id,
        cha_product_category_id: selectedCha?.id ?? null,
        alignment_status: status,
        match_type: matchType || null,
        confidence_score:
          confidence === "" ? null : Number(confidence),
        reviewed_by: reviewer.trim() || null,
        notes: notes.trim() || null,
      };

      const response = await api.post(
        "/hbd-cha-alignment/",
        payload
      );

      setMessage(
        response.data?.message || "Alignment saved successfully."
      );

      await loadHbdCategories(hbdSearch, offset, marketplaceFilter, statusFilter);
            await loadHistory(selectedHbd.id);
    } catch (err) {
      if (err.response?.status === 409 && err.response?.data?.conflict) {
        setConflict(err.response.data.conflict);
      }
      setError(
        err.response?.data?.error ||
          err.response?.data?.message ||
          "Could not save alignment."
      );
    } finally {
      setSaving(false);
    }
  }

  function runHbdSearch() {
    setHbdSearch(hbdQuery.trim());
    setSelectedHbd(null);
    setSelectedCha(null);
    setChaCategories([]);
    loadHbdCategories(hbdQuery.trim(), 0, marketplaceFilter, statusFilter);
  }

  return (
    <div className="p-4 md:p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-gray-900 dark:text-white">
            Product Category Alignment
          </h1>
          <p className="mt-1 text-sm text-gray-600 dark:text-gray-400">
            Align HBD marketplace categories with CityHangaround product categories. Preview auto-matches or review ambiguous branches.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={autoMapping}
            onClick={() => runAutoMap(true)}
            className={`${buttonClass} border border-blue-600 text-blue-700 hover:bg-blue-50 dark:text-blue-300`}
          >
            {autoMapping ? "Checking..." : "Preview Auto-Map"}
          </button>
          {autoMapPreview && autoMapPreview.eligible_count > 0 && (
            <button
              type="button"
              disabled={autoMapping}
              onClick={() => runAutoMap(false)}
              className={`${buttonClass} bg-green-600 text-white hover:bg-green-700`}
            >
              Apply Auto-Map ({autoMapPreview.eligible_count})
            </button>
          )}
        </div>
      </div>

      {syncStats && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm dark:border-gray-700 dark:bg-gray-900">
            <div className="text-xs text-gray-500">HBD Categories</div>
            <div className="mt-1 text-xl font-bold text-gray-900 dark:text-white">
              {Number(syncStats.total_hbd_categories || 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm dark:border-gray-700 dark:bg-gray-900">
            <div className="text-xs text-gray-500">CHA Target Categories</div>
            <div className="mt-1 text-xl font-bold text-gray-900 dark:text-white">
              {Number(syncStats.total_cha_categories || 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm dark:border-gray-700 dark:bg-gray-900">
            <div className="text-xs text-gray-500">Aligned (Matched)</div>
            <div className="mt-1 text-xl font-bold text-green-700">
              {Number(syncStats.matched_count || 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm dark:border-gray-700 dark:bg-gray-900">
            <div className="text-xs text-gray-500">Unmapped / Pending</div>
            <div className="mt-1 text-xl font-bold text-amber-700">
              {Number(syncStats.unmapped_count || 0).toLocaleString()}
            </div>
          </div>
        </div>
      )}

      {autoMapPreview && (
        <div className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900 dark:border-blue-800 dark:bg-blue-950/50 dark:text-blue-200">
          <strong>Auto-Map Preview (Dry Run):</strong>{" "}
          {autoMapPreview.eligible_count} unambiguous categories ready to auto-map;{" "}
          {autoMapPreview.needs_review_count} ambiguous branches require manual review.
          {autoMapPreview.sample?.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-xs space-y-0.5">
              {autoMapPreview.sample.slice(0, 5).map((item) => (
                <li key={item.hbd_product_category_id}>
                  [{item.marketplace_name}] {item.hbd_category_path} →{" "}
                  <strong>{item.suggested?.category_path}</strong> (#{item.suggested?.cha_product_category_id})
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
          {error}
        </div>
      )}

      {conflict && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-950 dark:text-amber-200">
          <strong>Branch Conflict:</strong> {conflict.message}
        </div>
      )}

      {message && (
        <div className="rounded-lg border border-green-300 bg-green-50 p-3 text-sm text-green-700 dark:bg-green-950 dark:text-green-300">
          {message}
        </div>
      )}

      <section className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900">
        <h2 className="mb-3 text-lg font-semibold text-gray-900 dark:text-white">
          1. HBD Marketplace Categories
        </h2>

        <div className="flex flex-col gap-2 sm:flex-row">
          <input
            className={inputClass}
            value={hbdQuery}
            onChange={(e) => setHbdQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") runHbdSearch();
            }}
            placeholder="Search category name or category path..."
          />
          <select
            className={`${inputClass} sm:w-48`}
            value={marketplaceFilter}
            onChange={(e) => {
              const next = e.target.value;
              setMarketplaceFilter(next);
              loadHbdCategories(hbdSearch, 0, next, statusFilter);
            }}
            aria-label="Filter by marketplace"
          >
            <option value="">All Marketplaces</option>
            {marketplaces.map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </select>
          <select
            className={`${inputClass} sm:w-44`}
            value={statusFilter}
            onChange={(e) => {
              const next = e.target.value;
              setStatusFilter(next);
              loadHbdCategories(hbdSearch, 0, marketplaceFilter, next);
            }}
            aria-label="Filter by alignment status"
          >
            <option value="">All Statuses</option>
            <option value="unmapped">Unmapped</option>
            {STATUS_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
          <button
            className={`${buttonClass} bg-blue-600 text-white hover:bg-blue-700`}
            onClick={runHbdSearch}
            disabled={loadingHbd}
          >
            {loadingHbd ? "Searching..." : "Search HBD"}
          </button>
        </div>

        <div className="mt-4 overflow-x-auto">
          <table className="w-full min-w-[700px] text-left text-sm">
            <thead>
              <tr className="border-b border-gray-200 text-gray-600 dark:border-gray-700 dark:text-gray-400">
                <th className="p-3">ID</th>
                <th className="p-3">Marketplace</th>
                <th className="p-3">Category Path</th>
                <th className="p-3">Status</th>
                <th className="p-3">CHA ID</th>
                <th className="p-3">Action</th>
              </tr>
            </thead>
            <tbody>
              {categories.map((category) => (
                <tr
                  key={category.id}
                  className={`border-b border-gray-100 dark:border-gray-800 ${
                    selectedHbd?.id === category.id
                      ? "bg-blue-50 dark:bg-blue-950"
                      : ""
                  }`}
                >
                  <td className="p-3">{category.id}</td>
                  <td className="p-3">
                    {category.marketplace_name || "—"}
                  </td>
                  <td className="max-w-md whitespace-normal p-3">
                    {category.category_path || "—"}
                  </td>
                  <td className="p-3">
                    {category.alignment_status || "pending"}
                  </td>
                  <td className="p-3">
                    {category.cha_product_category_id ?? "—"}
                  </td>
                  <td className="p-3">
                    <button
                      className="rounded-md bg-blue-600 px-3 py-1.5 text-white hover:bg-blue-700"
                      onClick={() => selectHbdCategory(category)}
                    >
                      Select
                    </button>
                  </td>
                </tr>
              ))}

              {!loadingHbd && categories.length === 0 && (
                <tr>
                  <td
                    colSpan={6}
                    className="p-6 text-center text-gray-500"
                  >
                    No HBD categories found.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-4 flex items-center justify-between">
          <span className="text-xs text-gray-500">
            Showing {categories.length} records · Offset {offset}
          </span>
          <div className="flex gap-2">
            <button
              className={`${buttonClass} border border-gray-300 text-gray-700 dark:border-gray-600 dark:text-gray-200`}
              disabled={offset === 0 || loadingHbd}
              onClick={() =>
                loadHbdCategories(
                  hbdSearch,
                  Math.max(0, offset - PAGE_SIZE)
                )
              }
            >
              Previous
            </button>
            <button
              className={`${buttonClass} border border-gray-300 text-gray-700 dark:border-gray-600 dark:text-gray-200`}
              disabled={!hasNext || loadingHbd}
              onClick={() =>
                loadHbdCategories(hbdSearch, offset + PAGE_SIZE)
              }
            >
              Next
            </button>
          </div>
        </div>
      </section>

      {selectedHbd && (
        <section className="grid grid-cols-1 gap-6 xl:grid-cols-2">
          <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900">
            <h2 className="mb-3 text-lg font-semibold text-gray-900 dark:text-white">
              2. Selected HBD Category
            </h2>

            <div className="space-y-2 text-sm text-gray-700 dark:text-gray-300">
              <p>
                <strong>HBD ID:</strong> {selectedHbd.id}
              </p>
              <p>
                <strong>Marketplace:</strong>{" "}
                {selectedHbd.marketplace_name || "—"}
              </p>
              <p>
                <strong>Category:</strong>{" "}
                {selectedHbd.category_name || "—"}
              </p>
              <p>
                <strong>Full Category Path:</strong>
              </p>

              {suggestions.length > 0 && (
                <div className="mt-3 rounded-lg border border-blue-200 bg-blue-50/70 p-3 dark:border-blue-800 dark:bg-blue-950/40">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wide text-blue-800 dark:text-blue-300">
                      Branch-Aware Suggestions
                    </span>
                    {needsReview && (
                      <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800 dark:bg-amber-900 dark:text-amber-200">
                        Needs Review (Ambiguous Branch)
                      </span>
                    )}
                  </div>
                  <div className="space-y-1.5">
                    {suggestions.map((cand) => (
                      <button
                        key={cand.cha_product_category_id}
                        type="button"
                        onClick={() =>
                          selectExistingCha({
                            id: cand.cha_product_category_id,
                            name: cand.name,
                            category_path: cand.category_path,
                          })
                        }
                        className="flex w-full items-center justify-between rounded border border-blue-200 bg-white px-2.5 py-1.5 text-left text-xs hover:bg-blue-100 dark:border-blue-800 dark:bg-gray-900 dark:hover:bg-blue-900/50"
                      >
                        <span className="font-medium text-gray-900 dark:text-gray-100">
                          {cand.category_path}
                        </span>
                        <span className="ml-2 shrink-0 text-blue-600 dark:text-blue-400">
                          #{cand.cha_product_category_id} ({Math.round(cand.score * 100)}%)
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="rounded-lg bg-gray-100 p-3 break-words dark:bg-gray-800">
                {selectedHbd.category_path || "No category path"}
              </div>
            </div>

            <h3 className="mb-3 mt-6 font-semibold text-gray-900 dark:text-white">
              Search CityHangaround Categories
            </h3>

            <div className="flex flex-col gap-2 sm:flex-row">
              <input
                className={inputClass}
                value={chaQuery}
                onChange={(e) => setChaQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") searchChaCategories();
                }}
                placeholder="Search CHA category name or path..."
              />
              <button
                className={`${buttonClass} bg-indigo-600 text-white hover:bg-indigo-700`}
                onClick={searchChaCategories}
                disabled={loadingCha}
              >
                {loadingCha ? "Searching..." : "Search CHA"}
              </button>
            </div>

            <div className="mt-4 space-y-2">
              {chaCategories.map((category) => (
                <button
                  key={category.id}
                  onClick={() => selectExistingCha(category)}
                  className={`block w-full rounded-lg border p-3 text-left text-sm ${
                    selectedCha?.id === category.id
                      ? "border-indigo-500 bg-indigo-50 dark:bg-indigo-950"
                      : "border-gray-200 hover:bg-gray-50 dark:border-gray-700 dark:hover:bg-gray-800"
                  }`}
                >
                  <div className="font-semibold text-gray-900 dark:text-white">
                    {category.name} (ID: {category.id})
                  </div>
                  <div className="mt-1 break-words text-xs text-gray-500">
                    {category.category_path || "Path unavailable"}
                  </div>
                </button>
              ))}

              {selectedCha && (
                <div className="rounded-lg border border-green-300 bg-green-50 p-3 text-sm text-green-800 dark:bg-green-950 dark:text-green-200">
                  Selected CHA category: {selectedCha.name} — ID{" "}
                  {selectedCha.id}
                </div>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900">
            <h2 className="mb-4 text-lg font-semibold text-gray-900 dark:text-white">
              3. Alignment Details
            </h2>

            <div className="space-y-4">
              <div>
                <label className="mb-1 block text-sm font-medium">
                  Alignment Status
                </label>
                <select
                  className={inputClass}
                  value={status}
                  onChange={(e) => setStatus(e.target.value)}
                >
                  {STATUS_OPTIONS.map((item) => (
                    <option key={item} value={item}>
                      {item.replace("_", " ")}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-1 block text-sm font-medium">
                  Match Type
                </label>
                <select
                  className={inputClass}
                  value={matchType}
                  onChange={(e) => setMatchType(e.target.value)}
                >
                  <option value="manual">Manual</option>
                  <option value="exact_path">Exact Path</option>
                  <option value="reviewed">Reviewed</option>
                </select>
              </div>

              <div>
                <label className="mb-1 block text-sm font-medium">
                  Confidence Score (0–100)
                </label>
                <input
                  className={inputClass}
                  type="number"
                  min="0"
                  max="100"
                  step="0.01"
                  value={confidence}
                  onChange={(e) => setConfidence(e.target.value)}
                  placeholder="Example: 95"
                />
              </div>

              <div>
                <label className="mb-1 block text-sm font-medium">
                  Reviewer
                </label>
                <input
                  className={inputClass}
                  value={reviewer}
                  onChange={(e) => setReviewer(e.target.value)}
                  placeholder="Reviewer name"
                />
              </div>

              <div>
                <label className="mb-1 block text-sm font-medium">
                  Notes
                </label>
                <textarea
                  className={inputClass}
                  rows={4}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  placeholder="Reason for mapping or review..."
                />
              </div>

              <button
                className={`${buttonClass} w-full bg-green-600 text-white hover:bg-green-700`}
                onClick={saveAlignment}
                disabled={saving}
              >
                {saving ? "Saving..." : "Save Alignment"}
              </button>

              <p className="text-xs text-gray-500">
                Saving creates or updates the dedicated alignment record
                and records mapping changes in its history table.
                No HBD master category is merged or deleted.
              </p>
            </div>
          </div>
        </section>
      )}
            {selectedHbd && (
        <section className="rounded-xl border border-gray-200 bg-white p-4 shadow-sm dark:border-gray-700 dark:bg-gray-900">
          <h2 className="mb-3 text-lg font-semibold text-gray-900 dark:text-white">
            4. Alignment History
          </h2>

          {loadingHistory ? (
            <p className="text-sm text-gray-500">
              Loading history...
            </p>
          ) : history.length === 0 ? (
            <p className="text-sm text-gray-500">
              No alignment history available for this category.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[750px] text-left text-sm">
                <thead>
                  <tr className="border-b dark:border-gray-700">
                    <th className="p-3">Date</th>
                    <th className="p-3">Action</th>
                    <th className="p-3">Old CHA ID</th>
                    <th className="p-3">New CHA ID</th>
                    <th className="p-3">Match Type</th>
                    <th className="p-3">Confidence</th>
                    <th className="p-3">Reviewer</th>
                  </tr>
                </thead>
                <tbody>
                  {history.map((item) => (
                    <tr
                      key={item.id}
                      className="border-b dark:border-gray-800"
                    >
                      <td className="p-3">
                        {item.created_at
                          ? new Date(item.created_at).toLocaleString()
                          : "—"}
                      </td>
                      <td className="p-3">{item.action || "—"}</td>
                      <td className="p-3">
                        {item.old_cha_category_id ?? "—"}
                      </td>
                      <td className="p-3">
                        {item.new_cha_category_id ?? "—"}
                      </td>
                      <td className="p-3">{item.match_type || "—"}</td>
                      <td className="p-3">
                        {item.confidence_score ?? "—"}
                      </td>
                      <td className="p-3">{item.changed_by || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>

              {history.some((item) => item.notes) && (
                <div className="mt-4 space-y-2">
                  {history
                    .filter((item) => item.notes)
                    .map((item) => (
                      <div
                        key={`note-${item.id}`}
                        className="rounded-lg bg-gray-50 p-3 text-sm dark:bg-gray-800"
                      >
                        <strong>History #{item.id} notes:</strong>{" "}
                        {item.notes}
                      </div>
                    ))}
                </div>
              )}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
