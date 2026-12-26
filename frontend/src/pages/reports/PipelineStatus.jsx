import { useState, useEffect, useCallback } from "react";
import api from "../../configs/api";

const STAGE_DEFS = [
  { name: "Raw Ingest (Master + Item Sources)", key: "raw_ingest", snapKey: "raw_combined", color: "bg-blue-500" },
  { name: "Clean Full Contacts / Tier 1", key: "tier1_clean", snapKey: "master_clean_contacts", color: "bg-indigo-500" },
  { name: "Location & Area Verified (India Master)", key: "geo_mapped", snapKey: "loc_verified_complete", color: "bg-purple-500" },
  { name: "CHA Category Mapped", key: "catalog_mapped", snapKey: "cha_category_mapped", color: "bg-amber-500" },
  { name: "CHA Sync-Ready Listings (Gold)", key: "live_ready", snapKey: "sync_ready_full", color: "bg-green-500" },
];

function fmt(n) {
  if (typeof n !== "number" || Number.isNaN(n)) return "—";
  return n.toLocaleString("en-IN");
}

export default function PipelineStatus() {
  const [stages, setStages] = useState(STAGE_DEFS.map((s) => ({ ...s, value: null })));
  const [syncSummary, setSyncSummary] = useState(null);
  const [matrixSnap, setMatrixSnap] = useState(null);
  const [apiOnline, setApiOnline] = useState(true);

  const fetchStatus = useCallback(async () => {
    try {
      const [matrixRes, syncRes, pipeRes] = await Promise.allSettled([
        api.get("/readiness-matrix/overview"),
        api.get("/sync-control/overview"),
        api.get("/pipeline-status"),
      ]);

      const matrixBody = matrixRes.status === "fulfilled" ? matrixRes.value?.data : null;
      const matrixData = matrixBody?.data || matrixBody;
      const syncData = syncRes.status === "fulfilled" ? syncRes.value?.data?.data : null;
      const pipeData = pipeRes.status === "fulfilled" ? pipeRes.value?.data : null;

      if (!matrixData && !syncData && !pipeData) {
        setApiOnline(false);
        return;
      }
      setApiOnline(true);

      const lsum = matrixData?.listing_summary || {};
      setMatrixSnap(matrixData || null);
      setSyncSummary(syncData || null);

      const pipeCounts = {};
      if (pipeData && Array.isArray(pipeData.stages)) {
        for (const st of pipeData.stages) {
          if (st?.key && typeof st.count === "number") pipeCounts[st.key] = st.count;
        }
      } else if (pipeData && pipeData.stages && typeof pipeData.stages === "object") {
        Object.assign(pipeCounts, pipeData.stages);
      }

      setStages(
        STAGE_DEFS.map((s) => {
          const val =
            typeof lsum[s.snapKey] === "number"
              ? lsum[s.snapKey]
              : typeof pipeCounts[s.key] === "number"
              ? pipeCounts[s.key]
              : typeof pipeData?.[s.key] === "number"
              ? pipeData[s.key]
              : null;
          return { ...s, value: val };
        })
      );
    } catch {
      setApiOnline(false);
    }
  }, []);

  useEffect(() => {
    fetchStatus();
    const interval = setInterval(fetchStatus, 15000);
    return () => clearInterval(interval);
  }, [fetchStatus]);

  const numericValues = stages.map((s) => (typeof s.value === "number" ? s.value : 0));
  const maxValue = Math.max(1, ...numericValues);
  const psum = matrixSnap?.product_summary || {};

  return (
    <main className="min-h-screen bg-blue-gray-50/50 p-4 md:p-6">
      <header className="mb-8">
        <p className="text-xs font-bold uppercase tracking-[0.2em] text-blue-600">
          HBD ETL & Pipeline (Single Source of Truth)
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-blue-gray-900">
          Pipeline Completion Status
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-blue-gray-600">
          Live Bronze to Silver to Gold readiness and CityHangaround sync funnel.
          {!apiOnline && (
            <span className="ml-2 text-red-600 font-medium">
              (API unavailable — live counts could not be loaded)
            </span>
          )}
        </p>
      </header>

      <div className="max-w-4xl space-y-4">
        {stages.map((stage, idx) => {
          const num = typeof stage.value === "number" ? stage.value : 0;
          const pct = maxValue > 0 && stage.value !== null ? Math.max(4, (num / maxValue) * 100) : 0;
          return (
            <div key={stage.key} className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between mb-3">
                <div className="flex items-center gap-3">
                  <span className="flex h-8 w-8 items-center justify-center rounded-full bg-blue-gray-100 text-sm font-bold text-blue-gray-700">
                    {idx + 1}
                  </span>
                  <h3 className="font-semibold text-blue-gray-900">{stage.name}</h3>
                </div>
                <span className="text-lg font-bold tabular-nums text-blue-gray-900">
                  {fmt(stage.value)}
                </span>
              </div>
              <div className="h-4 w-full overflow-hidden rounded-full bg-blue-gray-50">
                <div
                  className={`h-full rounded-full ${stage.color} transition-all duration-700`}
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>

      {/* Unified CHA Sync & Product Catalog Alignment Cards */}
      <div className="mt-8 grid max-w-4xl grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase text-blue-gray-500">Unsynced Ready Listings</p>
          <p className="mt-1 text-2xl font-bold text-green-700">{fmt(matrixSnap?.listing_summary?.sync_ready_unsynced)}</p>
        </div>
        <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase text-blue-gray-500">CHA Live Pages</p>
          <p className="mt-1 text-2xl font-bold text-blue-800">{fmt(syncSummary?.cha_total_pages)}</p>
        </div>
        <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase text-blue-gray-500">Ready Catalog Products</p>
          <p className="mt-1 text-2xl font-bold text-purple-700">{fmt(psum.sync_ready_full)}</p>
        </div>
        <div className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-sm">
          <p className="text-xs font-semibold uppercase text-blue-gray-500">Synced Affiliate Products</p>
          <p className="mt-1 text-2xl font-bold text-indigo-700">{fmt(syncSummary?.cha_total_affiliate_products ?? psum.synced_affiliate_products)}</p>
        </div>
      </div>
    </main>
  );
}
