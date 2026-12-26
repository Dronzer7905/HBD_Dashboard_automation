import { useState, useEffect, useCallback } from "react";
import { Link } from "react-router-dom";
import api from "../../configs/api";

function fmt(v) {
  if (typeof v !== "number" || Number.isNaN(v)) return "—";
  return v.toLocaleString("en-IN");
}

const SCRAPER_FLEET = [
  { name: "News", schedule: "Every 45 minutes" },
  { name: "Zepto / Blinkit", schedule: "Daily 2 AM" },
  { name: "Zomato Menus", schedule: "Tue / Thu, 3 AM" },
  { name: "GDrive Sync", schedule: "Sunday, 1 AM" },
];

export default function CommandCenter() {
  const [kpis, setKpis] = useState([
    { label: "Canonical Listings", value: "—", accent: "border-blue-500" },
    { label: "Location & Area Verified", value: "—", accent: "border-violet-500" },
    { label: "Sync-Ready Queue (Unsynced)", value: "—", accent: "border-emerald-500" },
    { label: "CHA Live Listings / Catalog", value: "—", accent: "border-amber-500" },
  ]);
  const [apiOnline, setApiOnline] = useState(true);
  const [targetLabel, setTargetLabel] = useState("—");
  const [chaAffCount, setChaAffCount] = useState(null);

  const fetchPipelineStatus = useCallback(async () => {
    try {
      const [matrixRes, syncRes] = await Promise.allSettled([
        api.get("/readiness-matrix/overview"),
        api.get("/sync-control/overview"),
      ]);
      const matrixBody = matrixRes.status === "fulfilled" ? matrixRes.value?.data : null;
      const matrixData = matrixBody?.data || matrixBody;
      const syncData = syncRes.status === "fulfilled" ? syncRes.value?.data?.data : null;

      if (!matrixData && !syncData) {
        setApiOnline(false);
        return;
      }
      setApiOnline(true);
      const lsum = matrixData?.listing_summary || {};
      const psum = matrixData?.product_summary || {};
      const chaPages = syncData?.cha_total_pages ?? lsum.cha_existing_pages;
      const chaCatalog = syncData?.cha_total_catalog_items ?? psum.synced_catalog_items;
      setTargetLabel(syncData?.cha_target?.target_label || "Connected");
      setChaAffCount(syncData?.cha_total_affiliate_products ?? null);

      setKpis([
        { label: "Canonical Listings (Gold)", value: fmt(lsum.canonical_listing_master), accent: "border-blue-500" },
        { label: "Location & Area Verified", value: fmt(lsum.loc_verified_complete), accent: "border-violet-500" },
        { label: "Sync-Ready Queue (Unsynced)", value: fmt(lsum.sync_ready_unsynced), accent: "border-emerald-500" },
        {
          label: "CHA Live (Pages / Catalog)",
          value: `${fmt(chaPages)} / ${fmt(chaCatalog)}`,
          accent: "border-amber-500",
        },
      ]);
    } catch {
      setApiOnline(false);
    }
  }, []);

  useEffect(() => {
    fetchPipelineStatus();
    const interval = setInterval(fetchPipelineStatus, 30000);
    return () => clearInterval(interval);
  }, [fetchPipelineStatus]);

  return (
    <main className="min-h-screen bg-blue-gray-50/50 p-4 md:p-6">
      <header className="mb-8 flex flex-wrap items-center justify-between gap-4">
        <div>
          <p className="text-xs font-bold uppercase tracking-[0.2em] text-blue-600">
            Executive Overview
          </p>
          <h1 className="mt-2 text-3xl font-bold tracking-tight text-blue-gray-900">
            Manager Command Center
          </h1>
          <p className="mt-2 max-w-2xl text-sm text-blue-gray-600">
            Consolidated live readiness, location governance, and CityHangaround sync progress.
            {" "}Target: <strong>{targetLabel}</strong> | Live Affiliates: <strong>{chaAffCount === null ? "—" : fmt(chaAffCount)}</strong>.
            {!apiOnline && (
              <span className="ml-2 text-red-600 font-medium">
                (Backend API unreachable — refresh once server is up)
              </span>
            )}
          </p>
        </div>
        <Link
          to="/dashboard/admin/sync-control"
          className="inline-flex items-center rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-indigo-700"
        >
          Open Live Sync Launcher
        </Link>
      </header>

      {/* KPI Row */}
      <section className="mb-8">
        <h2 className="mb-4 text-sm font-bold uppercase tracking-wider text-blue-gray-500">
          Pipeline KPIs
        </h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          {kpis.map((kpi) => (
            <article
              key={kpi.label}
              className={`rounded-xl border border-blue-gray-100 border-l-4 ${kpi.accent} bg-white p-5 shadow-sm`}
            >
              <p className="text-sm font-medium text-blue-gray-600">{kpi.label}</p>
              <p className="mt-3 text-3xl font-bold tabular-nums text-blue-gray-900">
                {kpi.value}
              </p>
            </article>
          ))}
        </div>
      </section>

      {/* System Health */}
      <section className="mb-8">
        <h2 className="mb-4 text-sm font-bold uppercase tracking-wider text-blue-gray-500">
          System Health
        </h2>
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {[
            { name: "PostgreSQL Pool", detail: apiOnline ? "Connected (testpostgrey)" : "Offline" },
            { name: "CHA Database Bridge", detail: "Read/Sync governed via approval gate" },
            { name: "Zero-NA Governance", detail: "Location + Slug guards active" },
          ].map((sys) => (
            <article
              key={sys.name}
              className="flex items-center justify-between rounded-xl border border-blue-gray-100 bg-white p-5 shadow-sm"
            >
              <div>
                <p className="font-semibold text-blue-gray-900">{sys.name}</p>
                <p className="mt-1 text-xs text-blue-gray-500">{sys.detail}</p>
              </div>
              <span className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-semibold ${apiOnline ? "bg-green-50 text-green-700" : "bg-red-50 text-red-700"}`}>
                <span className={`h-2 w-2 rounded-full ${apiOnline ? "bg-green-500" : "bg-red-500"}`} />
                {apiOnline ? "Online" : "Offline"}
              </span>
            </article>
          ))}
        </div>
      </section>

      {/* Scheduled Scrapers */}
      <section>
        <h2 className="mb-4 text-sm font-bold uppercase tracking-wider text-blue-gray-500">
          Scraper Fleet Status
        </h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {SCRAPER_FLEET.map((s) => (
            <article
              key={s.name}
              className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-sm"
            >
              <div className="flex items-center justify-between">
                <p className="font-semibold text-blue-gray-900">{s.name}</p>
                <span className="h-2.5 w-2.5 rounded-full bg-blue-500" />
              </div>
              <p className="mt-2 text-xs text-blue-gray-500">{s.schedule}</p>
            </article>
          ))}
        </div>
      </section>
    </main>
  );
}
