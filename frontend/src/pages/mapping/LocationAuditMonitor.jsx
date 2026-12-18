import { useCallback, useEffect, useState } from "react";
import api from "../../configs/api";

const PAGE_SIZE = 25;

function fmt(val) {
  return Number(val || 0).toLocaleString("en-US");
}

function ResolutionBadge({ status }) {
  const styles = {
    VALID_VERIFIED: "border-emerald-200 bg-emerald-50 text-emerald-700",
    APPROVED_FIX: "border-emerald-200 bg-emerald-50 text-emerald-700",
    AUTO_APPLIED_SAFE: "border-teal-200 bg-teal-50 text-teal-700",
    PENDING_REVIEW: "border-amber-200 bg-amber-50 text-amber-800",
    REQUIRES_ADDRESS_EVIDENCE: "border-red-200 bg-red-50 text-red-700",
    IGNORED: "border-gray-200 bg-gray-100 text-gray-600",
  };
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
        styles[status] || "border-blue-gray-200 bg-blue-gray-50 text-blue-gray-700"
      }`}
    >
      {status}
    </span>
  );
}

export default function LocationAuditMonitor() {
  const [overview, setOverview] = useState(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState("");

  const [issues, setIssues] = useState([]);
  const [pagination, setPagination] = useState({ page: 1, total_pages: 1, total: 0 });
  const [issuesLoading, setIssuesLoading] = useState(true);
  const [query, setQuery] = useState({
    page: 1,
    status: "all",
    mismatch_type: "all",
    source_db: "all",
    search: "",
  });
  const [searchInput, setSearchInput] = useState("");

  const [pinInput, setPinInput] = useState("");
  const [pinResults, setPinResults] = useState(null);
  const [pinError, setPinError] = useState("");
  const [pinLoading, setPinLoading] = useState(false);

  const [scanResult, setScanResult] = useState(null);
  const [scanRunning, setScanRunning] = useState(false);

  const [editingIssue, setEditingIssue] = useState(null);
  const [editForm, setEditForm] = useState({
    state: "",
    city: "",
    area: "",
    pincode: "",
    reviewer_note: "",
  });
  const [actionMsg, setActionMsg] = useState(null);
  const [saving, setSaving] = useState(false);

  const loadOverview = useCallback(async () => {
    setOverviewLoading(true);
    setOverviewError("");
    try {
      const res = await api.get("/location-audit/overview");
      setOverview(res?.data?.data || null);
    } catch (err) {
      setOverviewError(
        err?.response?.data?.message || err?.message || "Failed to load location governance metrics.",
      );
    } finally {
      setOverviewLoading(false);
    }
  }, []);

  const loadIssues = useCallback(async (q) => {
    setIssuesLoading(true);
    try {
      const res = await api.get("/location-audit/issues", {
        params: {
          page: q.page,
          limit: PAGE_SIZE,
          status: q.status,
          mismatch_type: q.mismatch_type,
          source_db: q.source_db,
          search: q.search || undefined,
        },
      });
      const data = res?.data?.data || {};
      setIssues(data.items || []);
      setPagination(data.pagination || { page: 1, total_pages: 1, total: 0 });
    } catch (err) {
      setActionMsg({
        type: "error",
        text: err?.response?.data?.message || err?.message || "Failed to load location audit queue.",
      });
    } finally {
      setIssuesLoading(false);
    }
  }, []);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    loadIssues(query);
  }, [query, loadIssues]);

  const handleRunScan = async () => {
    setScanRunning(true);
    setActionMsg(null);
    try {
      const res = await api.post("/location-audit/run-na-scan");
      setScanResult(res?.data?.data || null);
      await loadOverview();
    } catch (err) {
      setActionMsg({
        type: "error",
        text: err?.response?.data?.message || err?.message || "Live NA scan failed.",
      });
    } finally {
      setScanRunning(false);
    }
  };

  const handlePinLookup = async (e) => {
    e.preventDefault();
    const cleaned = pinInput.trim();
    if (!cleaned) return;
    setPinLoading(true);
    setPinError("");
    try {
      const res = await api.get(`/location-audit/pincode/${encodeURIComponent(cleaned)}`);
      setPinResults(res?.data?.data || []);
    } catch (err) {
      setPinResults(null);
      setPinError(err?.response?.data?.message || err?.message || "PIN lookup failed.");
    } finally {
      setPinLoading(false);
    }
  };

  const openResolveModal = (item) => {
    setEditingIssue(item);
    setEditForm({
      state: item.suggested_state || item.raw_state || "",
      city: item.suggested_city || item.raw_city || "",
      area: item.suggested_area || item.raw_area || "",
      pincode: item.suggested_pincode || item.raw_pincode || "",
      reviewer_note: item.reviewer_note || "",
    });
  };

  const submitResolve = async (action) => {
    if (!editingIssue) return;
    setSaving(true);
    setActionMsg(null);
    try {
      const res = await api.post(`/location-audit/issues/${editingIssue.issue_id}/resolve`, {
        action,
        ...editForm,
      });
      const updated = res?.data?.data?.updated_listing_master_rows ?? 0;
      setActionMsg({
        type: "success",
        text: `Issue #${editingIssue.issue_id} marked ${action} (${fmt(updated)} canonical listing rows updated).`,
      });
      setEditingIssue(null);
      await Promise.all([loadOverview(), loadIssues(query)]);
    } catch (err) {
      setActionMsg({
        type: "error",
        text: err?.response?.data?.message || err?.message || "Failed to save location fix.",
      });
    } finally {
      setSaving(false);
    }
  };

  const canon = overview?.canonical_master;
  const naShield = overview?.na_shield;
  const funnel = overview?.listing_location_funnel;
  const cha = overview?.cha_live_health;

  return (
    <div className="mx-auto max-w-7xl space-y-6 p-4 md:p-6">
      {/* Header + NA Shield */}
      <header className="rounded-2xl border border-blue-gray-100 bg-white p-6 shadow-sm">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div>
            <h1 className="text-2xl font-extrabold text-blue-gray-900">
              Location Governance, Zero-NA Shield &amp; Conflict Monitor
            </h1>
            <p className="mt-1 text-sm text-blue-gray-600">
              Zero-duplicate All-India Location Master, CityHangaround strict location gate, URL slug hygiene, and India Post PIN verification.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={handleRunScan}
              disabled={scanRunning}
              className="rounded-lg border border-emerald-300 bg-emerald-50 px-4 py-2 text-xs font-bold text-emerald-800 hover:bg-emerald-100 disabled:opacity-50"
            >
              {scanRunning ? "Scanning NA..." : "Run Live NA Scan"}
            </button>
            <button
              type="button"
              onClick={() => {
                loadOverview();
                loadIssues(query);
              }}
              className="rounded-lg border border-blue-200 bg-blue-50 px-4 py-2 text-xs font-bold text-blue-700 hover:bg-blue-100"
            >
              Refresh Metrics
            </button>
          </div>
        </div>

        {scanResult && (
          <div
            role="status"
            className="mt-4 rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-2.5 text-xs text-emerald-900"
          >
            <strong>Live NA Scan Complete:</strong> {fmt(scanResult.total_na_hits)} placeholder hits detected across{" "}
            <code>gold_mart.listing_master</code>.
          </div>
        )}

        {overviewError && (
          <div role="alert" className="mt-4 rounded-lg border border-red-200 bg-red-50 px-4 py-2 text-sm text-red-800">
            {overviewError}
          </div>
        )}

        {actionMsg && (
          <div
            role={actionMsg.type === "error" ? "alert" : "status"}
            className={`mt-4 rounded-lg border px-4 py-2.5 text-sm ${
              actionMsg.type === "error"
                ? "border-red-200 bg-red-50 text-red-800"
                : "border-emerald-200 bg-emerald-50 text-emerald-800"
            }`}
          >
            {actionMsg.text}
          </div>
        )}
      </header>

      {/* Top KPI Cards */}
      {!overviewLoading && overview && (
        <>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-xs">
              <p className="text-xs font-semibold uppercase text-blue-gray-500">All-India Canonical Locations</p>
              <p className="mt-1 text-2xl font-extrabold text-blue-gray-900">
                {fmt(canon?.total_locations)}
              </p>
              <p className="mt-1 text-xs text-blue-gray-600">
                {fmt(canon?.states_covered)} States/UTs • {fmt(canon?.cities_covered)} Cities
              </p>
            </div>

            <div className="rounded-xl border border-indigo-200 bg-indigo-50/40 p-4 shadow-xs">
              <p className="text-xs font-semibold uppercase text-indigo-700">India Post PIN Directory</p>
              <p className="mt-1 text-2xl font-extrabold text-indigo-900">
                {fmt(canon?.india_post_unique_pincodes)} PINs
              </p>
              <p className="mt-1 text-xs text-indigo-700">
                {fmt(canon?.india_post_offices)} post offices verified
              </p>
            </div>

            <div
              className={`rounded-xl border p-4 shadow-xs ${
                (naShield?.listing_master_na_leaks || 0) === 0
                  ? "border-emerald-200 bg-emerald-50/40"
                  : "border-red-200 bg-red-50/40"
              }`}
            >
              <p className="text-xs font-semibold uppercase text-blue-gray-600">Zero-NA Shield (Listing Master)</p>
              <p className="mt-1 text-2xl font-extrabold text-blue-gray-900">
                {fmt(naShield?.listing_master_na_leaks)} leaks
              </p>
              <p className="mt-1 text-xs text-blue-gray-600">
                Source scrub hits remaining: {naShield?.source_tables_na_hits ?? "Pending"}
              </p>
            </div>

            <div className="rounded-xl border border-blue-200 bg-blue-50/40 p-4 shadow-xs">
              <p className="text-xs font-semibold uppercase text-blue-700">Strict Sync Location Gate</p>
              <p className="mt-1 text-2xl font-extrabold text-blue-900">
                {fmt(funnel?.loc_verified_complete)}
              </p>
              <p className="mt-1 text-xs text-blue-800">
                Blocked — No Area: {fmt(funnel?.loc_missing_area_blocked)} • Conflicts: {fmt(funnel?.loc_conflict_blocked)}
              </p>
            </div>
          </div>

          {/* CHA Live Health & India Post PIN Lookup */}
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            <div className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-xs">
              <h2 className="text-sm font-extrabold uppercase tracking-wide text-blue-gray-800">
                CityHangaround Location &amp; URL Hygiene
              </h2>
              {cha && !cha.error ? (
                <div className="mt-3 grid grid-cols-2 gap-3 text-xs">
                  <div className="rounded-lg bg-blue-gray-50/70 p-3">
                    <span className="text-blue-gray-500">Total Live CHA Pages</span>
                    <p className="mt-0.5 text-lg font-extrabold text-blue-gray-900">{fmt(cha.total_pages)}</p>
                  </div>
                  <div className="rounded-lg bg-blue-gray-50/70 p-3">
                    <span className="text-blue-gray-500">CHA Pincode Master</span>
                    <p className="mt-0.5 text-lg font-extrabold text-blue-gray-900">{fmt(cha.pincode_master_rows)}</p>
                  </div>
                  <div className="rounded-lg bg-amber-50 p-3">
                    <span className="text-amber-800">CHA Pages Missing Area ID</span>
                    <p className="mt-0.5 text-lg font-extrabold text-amber-900">{fmt(cha.pages_missing_area_id)}</p>
                  </div>
                  <div className="rounded-lg bg-amber-50 p-3">
                    <span className="text-amber-800">Recent Slugs With Hex Suffix</span>
                    <p className="mt-0.5 text-lg font-extrabold text-amber-900">{fmt(cha.random_hex_slugs)}</p>
                  </div>
                </div>
              ) : (
                <p className="mt-2 text-xs text-blue-gray-500">
                  Live CHA snapshot unavailable ({cha?.error || "CHA_URL not configured"}).
                </p>
              )}
            </div>

            <div className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-xs">
              <h2 className="text-sm font-extrabold uppercase tracking-wide text-blue-gray-800">
                Authoritative India Post PIN Lookup
              </h2>
              <form onSubmit={handlePinLookup} className="mt-3 flex gap-2">
                <input
                  type="text"
                  maxLength={6}
                  aria-label="Enter 6-digit PIN code"
                  value={pinInput}
                  onChange={(e) => setPinInput(e.target.value)}
                  placeholder="Enter 6-digit PIN (e.g. 110001 or 194104)..."
                  className="flex-1 rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
                />
                <button
                  type="submit"
                  disabled={pinLoading}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-bold text-white hover:bg-indigo-700"
                >
                  {pinLoading ? "Checking..." : "Verify PIN"}
                </button>
              </form>
              {pinError && <p className="mt-2 text-xs text-red-700">{pinError}</p>}
              {Array.isArray(pinResults) && (
                <div className="mt-3 max-h-36 overflow-y-auto rounded-lg border border-blue-gray-100">
                  {pinResults.length === 0 ? (
                    <p className="p-3 text-xs text-blue-gray-500">PIN not found in India Post directory.</p>
                  ) : (
                    <table className="w-full text-left text-xs">
                      <thead className="bg-blue-gray-50 text-blue-gray-600">
                        <tr>
                          <th className="px-2.5 py-1.5">Post Office / Locality</th>
                          <th className="px-2.5 py-1.5">District / Taluk</th>
                          <th className="px-2.5 py-1.5">State</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-blue-gray-100">
                        {pinResults.map((p, i) => (
                          <tr key={`${p.pincode}-${p.office_name}-${i}`}>
                            <td className="px-2.5 py-1.5 font-semibold">{p.office_name}</td>
                            <td className="px-2.5 py-1.5">
                              {p.district}
                              {p.taluk ? ` (${p.taluk})` : ""}
                            </td>
                            <td className="px-2.5 py-1.5">{p.state_name}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              )}
            </div>
          </div>
        </>
      )}

      {/* Conflict & Audit Review Queue */}
      <section className="rounded-2xl border border-blue-gray-100 bg-white p-5 shadow-xs">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div>
            <h2 className="text-lg font-extrabold text-blue-gray-900">
              Location Mismatch &amp; Unverified Address Resolution Queue
            </h2>
            <p className="text-xs text-blue-gray-500">
              Includes Shuchi&apos;s QA mismatch clusters and automated India Post conflict checks. Unverified records remain blocked from CityHangaround sync until resolved.
            </p>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            setQuery((q) => ({ ...q, page: 1, search: searchInput.trim() }));
          }}
          className="mt-4 flex flex-wrap items-center gap-3"
        >
          <input
            type="text"
            aria-label="Search location issues"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search raw/verified city, state, area, PIN, or listing..."
            className="min-w-[220px] flex-1 rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
          />
          <select
            aria-label="Filter resolution status"
            value={query.status}
            onChange={(e) => setQuery((q) => ({ ...q, page: 1, status: e.target.value }))}
            className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
          >
            <option value="all">All Statuses</option>
            <option value="PENDING_REVIEW">Pending Review</option>
            <option value="REQUIRES_ADDRESS_EVIDENCE">Requires Address Evidence (Blocked)</option>
            <option value="APPROVED_FIX">Approved Fix</option>
            <option value="VALID_VERIFIED">Valid Verified</option>
            <option value="IGNORED">Ignored</option>
          </select>
          <select
            aria-label="Filter mismatch type"
            value={query.mismatch_type}
            onChange={(e) => setQuery((q) => ({ ...q, page: 1, mismatch_type: e.target.value }))}
            className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
          >
            <option value="all">All Mismatch Types</option>
            <option value="CITY_STATE_MISMATCH">City/State Mismatch</option>
            <option value="AREA_CITY_MISMATCH">Area/City Mismatch</option>
            <option value="SPELLING_VARIANT">Spelling Variant</option>
            <option value="VALID">Valid</option>
          </select>
          <select
            aria-label="Filter source DB"
            value={query.source_db}
            onChange={(e) => setQuery((q) => ({ ...q, page: 1, source_db: e.target.value }))}
            className="rounded-lg border border-blue-gray-200 px-3 py-2 text-sm"
          >
            <option value="all">All Sources</option>
            <option value="Dashboard">Dashboard (HBD)</option>
            <option value="CHA">CityHangaround (CHA)</option>
          </select>
          <button
            type="submit"
            className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-bold text-white hover:bg-blue-700"
          >
            Filter
          </button>
        </form>

        <div className="mt-4 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-blue-gray-100 bg-blue-gray-50/70 text-xs uppercase text-blue-gray-600">
                <th className="px-3 py-2.5">Source</th>
                <th className="px-3 py-2.5">Raw (Area / City / State / PIN)</th>
                <th className="px-3 py-2.5">Verified / Suggested Fix</th>
                <th className="px-3 py-2.5">Type &amp; Evidence</th>
                <th className="px-3 py-2.5 text-right">Rows</th>
                <th className="px-3 py-2.5">Status</th>
                <th className="px-3 py-2.5 text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-blue-gray-100">
              {issuesLoading ? (
                <tr>
                  <td colSpan={7} className="px-3 py-8 text-center text-blue-gray-500">
                    Loading location audit queue...
                  </td>
                </tr>
              ) : issues.length === 0 ? (
                <tr>
                  <td colSpan={7} className="px-3 py-8 text-center text-blue-gray-500">
                    No matching location issues found.
                  </td>
                </tr>
              ) : (
                issues.map((item) => (
                  <tr key={item.issue_id} className="hover:bg-blue-gray-50/40">
                    <td className="px-3 py-2.5 text-xs">
                      <span className="font-bold text-blue-gray-800">{item.source_db}</span>
                      <div className="text-blue-gray-500">{item.source_table}</div>
                    </td>
                    <td className="px-3 py-2.5 text-xs">
                      <div className="font-semibold text-blue-gray-900">
                        {[item.raw_area || "—", item.raw_city || "—", item.raw_state || "—"].join(" / ")}
                      </div>
                      <div className="text-blue-gray-500">
                        PIN: {item.raw_pincode || "—"} {item.sample_listing_name ? `• ${item.sample_listing_name}` : ""}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-xs">
                      <div className="font-semibold text-emerald-800">
                        {[item.suggested_area || "—", item.suggested_city || "—", item.suggested_state || "—"].join(" / ")}
                      </div>
                      <div className="text-blue-gray-500">
                        PIN: {item.suggested_pincode || "—"}
                        {item.suggested_cha_city_id ? ` • CHA City #${item.suggested_cha_city_id}` : ""}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-xs">
                      <span className="font-semibold text-blue-gray-800">{item.mismatch_type}</span>
                      {item.verification_reference && (
                        <div>
                          <a
                            href={item.verification_reference}
                            target="_blank"
                            rel="noreferrer"
                            className="text-blue-600 underline"
                          >
                            Source Ref
                          </a>
                        </div>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right font-bold text-blue-gray-900">
                      {fmt(item.record_count)}
                    </td>
                    <td className="px-3 py-2.5">
                      <ResolutionBadge status={item.resolution_status} />
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => openResolveModal(item)}
                        className="rounded border border-blue-200 bg-blue-50 px-2.5 py-1 text-xs font-bold text-blue-700 hover:bg-blue-100"
                      >
                        Fix / Review
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-4 flex items-center justify-between text-xs text-blue-gray-600">
          <span>
            Page {pagination.page} of {pagination.total_pages} ({fmt(pagination.total)} clusters)
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={pagination.page <= 1}
              onClick={() => setQuery((q) => ({ ...q, page: Math.max(1, q.page - 1) }))}
              className="rounded border border-blue-gray-200 px-3 py-1 font-semibold disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={pagination.page >= pagination.total_pages}
              onClick={() => setQuery((q) => ({ ...q, page: q.page + 1 }))}
              className="rounded border border-blue-gray-200 px-3 py-1 font-semibold disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      </section>

      {/* Edit / Resolve Modal */}
      {editingIssue && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
        >
          <div className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl">
            <h3 className="text-lg font-extrabold text-blue-gray-900">
              Review Location Cluster #{editingIssue.issue_id}
            </h3>
            <p className="mt-1 text-xs text-blue-gray-500">
              Raw: {editingIssue.raw_area || "—"} / {editingIssue.raw_city || "—"} / {editingIssue.raw_state || "—"} (PIN {editingIssue.raw_pincode || "—"})
            </p>
            {editingIssue.verification_notes && (
              <p className="mt-2 rounded bg-blue-gray-50 p-2.5 text-xs text-blue-gray-700">
                {editingIssue.verification_notes}
              </p>
            )}

            <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="text-xs font-semibold text-blue-gray-700">
                Canonical State
                <input
                  type="text"
                  value={editForm.state}
                  onChange={(e) => setEditForm((f) => ({ ...f, state: e.target.value }))}
                  className="mt-1 w-full rounded border border-blue-gray-200 px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="text-xs font-semibold text-blue-gray-700">
                Canonical City
                <input
                  type="text"
                  value={editForm.city}
                  onChange={(e) => setEditForm((f) => ({ ...f, city: e.target.value }))}
                  className="mt-1 w-full rounded border border-blue-gray-200 px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="text-xs font-semibold text-blue-gray-700">
                Verified Area / Locality
                <input
                  type="text"
                  value={editForm.area}
                  onChange={(e) => setEditForm((f) => ({ ...f, area: e.target.value }))}
                  className="mt-1 w-full rounded border border-blue-gray-200 px-2.5 py-1.5 text-sm"
                />
              </label>
              <label className="text-xs font-semibold text-blue-gray-700">
                6-Digit PIN (Optional if Unknown)
                <input
                  type="text"
                  maxLength={6}
                  value={editForm.pincode}
                  onChange={(e) => setEditForm((f) => ({ ...f, pincode: e.target.value }))}
                  className="mt-1 w-full rounded border border-blue-gray-200 px-2.5 py-1.5 text-sm"
                />
              </label>
            </div>

            <label className="mt-3 block text-xs font-semibold text-blue-gray-700">
              Reviewer Note
              <textarea
                rows={2}
                value={editForm.reviewer_note}
                onChange={(e) => setEditForm((f) => ({ ...f, reviewer_note: e.target.value }))}
                className="mt-1 w-full rounded border border-blue-gray-200 px-2.5 py-1.5 text-sm"
              />
            </label>

            <div className="mt-5 flex flex-wrap justify-end gap-2">
              <button
                type="button"
                disabled={saving}
                onClick={() => setEditingIssue(null)}
                className="rounded-lg border border-blue-gray-200 px-3 py-1.5 text-xs font-bold text-blue-gray-700"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => submitResolve("REQUIRES_ADDRESS_EVIDENCE")}
                className="rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-bold text-red-700 hover:bg-red-100"
              >
                Block (Address Required)
              </button>
              <button
                type="button"
                disabled={saving}
                onClick={() => submitResolve("APPROVED_FIX")}
                className="rounded-lg bg-emerald-600 px-4 py-1.5 text-xs font-bold text-white hover:bg-emerald-700"
              >
                {saving ? "Saving..." : "Approve & Apply Fix"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
