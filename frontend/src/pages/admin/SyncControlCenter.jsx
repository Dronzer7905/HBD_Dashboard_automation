import React, { useState, useEffect, useCallback } from "react";
import { Link } from "react-router-dom";
import {
  Card,
  CardBody,
  CardHeader,
  Typography,
  Button,
  Chip,
  Tabs,
  TabsHeader,
  TabsBody,
  Tab,
  TabPanel,
  Alert,
  Dialog,
  DialogHeader,
  DialogBody,
  DialogFooter,
  Input,
  Progress,
} from "@material-tailwind/react";
import {
  ShieldCheckIcon,
  ExclamationTriangleIcon,
  ArrowPathIcon,
  LockClosedIcon,
  CheckCircleIcon,
  EyeIcon,
  CommandLineIcon,
  BellAlertIcon,
  ServerStackIcon,
  PlayIcon,
  StopIcon,
  WrenchScrewdriverIcon,
} from "@heroicons/react/24/solid";
import api from "../../configs/api";

function fmt(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return Number(n).toLocaleString("en-US");
}

const LANE_OPTIONS = {
  LISTINGS: [
    { label: "200 (Canary)", value: 200 },
    { label: "1,000", value: 1000 },
    { label: "10,000", value: 10000 },
    { label: "50,000", value: 50000 },
    { label: "250,000 (All Ready)", value: 250000 },
  ],
  CATALOG_PRODUCTS: [
    { label: "500 (Canary)", value: 500 },
    { label: "1,000", value: 1000 },
    { label: "5,000", value: 5000 },
    { label: "25,000", value: 25000 },
    { label: "100,000", value: 100000 },
  ],
  AFFILIATE_PRODUCTS: [
    { label: "50 (Canary)", value: 50 },
    { label: "250", value: 250 },
    { label: "1,000", value: 1000 },
    { label: "5,000", value: 5000 },
    { label: "50,000 (All Valid)", value: 50000 },
  ],
};

export default function SyncControlCenter() {
  const [activeTab, setActiveTab] = useState("staged");
  const [overview, setOverview] = useState(null);
  const [stagedItems, setStagedItems] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [logs, setLogs] = useState([]);
  const [trackedListings, setTrackedListings] = useState([]);
  const [trackedProducts, setTrackedProducts] = useState([]);
  const [trackedProductsTotal, setTrackedProductsTotal] = useState(0);
  const [affiliateStatus, setAffiliateStatus] = useState(null);
  const [affiliatePreview, setAffiliatePreview] = useState(null);
  const [preflightReport, setPreflightReport] = useState(null);
  const [preflightRunning, setPreflightRunning] = useState(false);
  const [jobs, setJobs] = useState([]);
  const [laneLimits, setLaneLimits] = useState({
    LISTINGS: 200,
    CATALOG_PRODUCTS: 1000,
    AFFILIATE_PRODUCTS: 100,
  });
  const [pendingAction, setPendingAction] = useState(null);
  const [confirmInput, setConfirmInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [actionMessage, setActionMessage] = useState(null);

  const fetchOverview = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/overview");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setOverview(res.data.data);
      }
    } catch (err) {
      console.error("Failed to load sync overview", err);
    }
  }, []);

  const fetchJobs = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/jobs?limit=15");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setJobs(Array.isArray(res.data.data?.items) ? res.data.data.items : []);
      }
    } catch (err) {
      console.error("Failed to load sync jobs", err);
    }
  }, []);

  const fetchStaged = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/staged?limit=50");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setStagedItems(Array.isArray(res.data.data?.items) ? res.data.data.items : []);
      }
    } catch (err) {
      console.error("Failed to load staged items", err);
    }
  }, []);

  const fetchAlerts = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/alerts");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setAlerts(Array.isArray(res.data.data) ? res.data.data : []);
      }
    } catch (err) {
      console.error("Failed to load alerts", err);
    }
  }, []);

  const fetchLogs = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/logs");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setLogs(Array.isArray(res.data.data) ? res.data.data : []);
      }
    } catch (err) {
      console.error("Failed to load logs", err);
    }
  }, []);

  const fetchTracked = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/tracked-listings");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setTrackedListings(Array.isArray(res.data.data) ? res.data.data : []);
      }
    } catch (err) {
      console.error("Failed to load tracked listings", err);
    }
  }, []);

  const fetchTrackedProducts = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/tracked-products?limit=200");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setTrackedProducts(Array.isArray(res.data.data?.items) ? res.data.data.items : []);
        setTrackedProductsTotal(res.data.data?.total || 0);
      }
    } catch (err) {
      console.error("Failed to load tracked products", err);
    }
  }, []);

  const fetchAffiliateStatus = useCallback(async () => {
    try {
      const res = await api.get("/sync-control/affiliate-status");
      if (res.data?.status === "success") {
        setAffiliateStatus(res.data.data || null);
      }
    } catch (err) {
      console.error("Failed to load affiliate sync status", err);
    }
  }, []);

  const reloadAll = useCallback(async () => {
    await Promise.all([
      fetchOverview(),
      fetchJobs(),
      fetchStaged(),
      fetchAlerts(),
      fetchLogs(),
      fetchTracked(),
      fetchTrackedProducts(),
      fetchAffiliateStatus(),
    ]);
  }, [
    fetchOverview,
    fetchJobs,
    fetchStaged,
    fetchAlerts,
    fetchLogs,
    fetchTracked,
    fetchTrackedProducts,
    fetchAffiliateStatus,
  ]);

  useEffect(() => {
    reloadAll();
    const interval = setInterval(reloadAll, 15000);
    return () => clearInterval(interval);
  }, [reloadAll]);

  const hasActiveJob = jobs.some((j) =>
    ["QUEUED", "RUNNING", "STOPPING"].includes(j.status)
  );

  useEffect(() => {
    if (!hasActiveJob) return undefined;
    const fast = setInterval(() => {
      fetchJobs();
      fetchOverview();
    }, 2500);
    return () => clearInterval(fast);
  }, [hasActiveJob, fetchJobs, fetchOverview]);

  const handleRunPreflight = async () => {
    setPreflightRunning(true);
    try {
      const res = await api.post("/sync-control/preflight", {});
      if (res.data?.status === "success") {
        const rep = res.data.data;
        setPreflightReport(rep);
        setActionMessage({
          type: rep.preflight_passed ? "success" : "amber",
          text: rep.preflight_passed
            ? `Preflight PASSED on ${rep.target?.target_label}. All 3 sync lanes unlocked.`
            : `Preflight found ${rep.blocking_reasons?.length || 1} prerequisite issue(s) on ${rep.target?.target_label}. Click "Repair Locations, Bridges & Reconcile Tracking" before syncing.`,
        });
        await fetchOverview();
      }
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err?.response?.data?.message || "Failed to run Target CHA preflight audit.",
      });
    } finally {
      setPreflightRunning(false);
    }
  };

  const handleAffiliateDryRun = async () => {
    try {
      const res = await api.post("/sync-control/affiliate-sync", {
        dry_run: true,
        limit: 25,
      });
      if (res.data?.status === "success") {
        setAffiliatePreview(res.data.data?.push || null);
        setActionMessage({
          type: "success",
          text: `Affiliate dry-run complete: ${res.data.data?.push?.eligible ?? 0} eligible, ${res.data.data?.push?.rejected_count ?? 0} rejected (0 DB writes).`,
        });
      }
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err.response?.data?.message || "Failed to run affiliate dry-run.",
      });
    }
  };

  const openConfirmModal = (action) => {
    setPendingAction(action);
    setConfirmInput("");
  };

  const handleConfirmExecute = async () => {
    if (confirmInput !== "APPROVE_SYNC_BATCH" || !pendingAction) {
      return;
    }
    setSubmitting(true);
    try {
      let res;
      if (pendingAction.kind === "REPAIR") {
        res = await api.post("/sync-control/repair-prereqs", {
          confirm_text: confirmInput,
          approved_by: "Lead Admin",
        });
      } else if (pendingAction.kind === "JOB") {
        res = await api.post("/sync-control/jobs/start", {
          job_type: pendingAction.jobType,
          limit: pendingAction.limit,
          confirm_text: confirmInput,
          approved_by: "Lead Admin",
        });
      }
      if (res?.data?.status === "success") {
        setActionMessage({
          type: "success",
          text: res.data.message || "Job started cleanly.",
        });
        setPendingAction(null);
        setConfirmInput("");
        await reloadAll();
      }
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err?.response?.data?.message || err.message || "Execution failed.",
      });
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancelJob = async (jobId) => {
    try {
      const res = await api.post(`/sync-control/jobs/${jobId}/cancel`, {});
      if (res.data?.status === "success") {
        setActionMessage({
          type: "amber",
          text: `Stop requested for job ${jobId.slice(0, 8)}... It will halt cleanly after the current chunk.`,
        });
        await fetchJobs();
      }
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err?.response?.data?.message || "Failed to cancel job.",
      });
    }
  };

  const chaTarget = overview?.cha_target || {};
  const preflightPassed = Boolean(
    preflightReport ? preflightReport.preflight_passed : chaTarget.preflight_passed
  );
  const blockingReasons =
    preflightReport?.blocking_reasons || chaTarget.blocking_reasons || [];
  const warnings = preflightReport?.warnings || chaTarget.warnings || [];
  const locGaps = preflightReport?.location_gaps || chaTarget.location_gaps || {};
  const bridgeGaps =
    preflightReport?.bridge_and_category_gaps || chaTarget.bridge_and_category_gaps || {};
  const drift = preflightReport?.tracking_drift || chaTarget.tracking_drift || {};

  return (
    <div className="mt-6 mb-8 flex flex-col gap-6">
      {/* Target Environment & Two-Step Preflight Gate */}
      <Alert
        color={preflightPassed ? "teal" : "amber"}
        icon={
          preflightPassed ? (
            <ShieldCheckIcon className="h-6 w-6 text-teal-900" />
          ) : (
            <LockClosedIcon className="h-6 w-6 text-amber-900" />
          )
        }
        className={`border-l-4 ${
          preflightPassed
            ? "border-teal-600 bg-teal-50 text-teal-900"
            : "border-amber-600 bg-amber-50 text-amber-900"
        } shadow-sm`}
      >
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <Typography variant="h6" className="font-bold">
                LIVE SYNC GATEWAY — TARGET:{" "}
                {chaTarget.target_label || "Checking CHA Target..."}
              </Typography>
              <Chip
                size="sm"
                color={overview?.cha_database_online ? "green" : "red"}
                value={overview?.cha_database_online ? "CHA ONLINE" : "CHA OFFLINE"}
              />
              <Chip
                size="sm"
                color={preflightPassed ? "teal" : "red"}
                value={preflightPassed ? "PREFLIGHT PASSED" : "PREFLIGHT / REPAIR REQUIRED"}
              />
              {(overview?.zero_affiliate_warning ||
                overview?.cha_total_affiliate_products === 0) && (
                <Chip
                  size="sm"
                  color="purple"
                  value="LIVE CHA AFFILIATES: 0 (AUTO-PROMOTE READY)"
                />
              )}
            </div>
            <Typography variant="small" className="opacity-90">
              Owner: <code>cityhangaround@gmail.com</code> (user_id=1). Step 1 audits target
              CityHangAround locations, bridges, and tracking parity. Step 2 repairs missing
              locations/bridges &amp; reconciles tracking before unlocking sync buttons.
            </Typography>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <Button
              size="sm"
              color="indigo"
              disabled={preflightRunning}
              onClick={handleRunPreflight}
              className="flex items-center gap-2"
            >
              <ShieldCheckIcon className="h-4 w-4" />
              {preflightRunning ? "Auditing Target CHA..." : "1. Check Target CHA (Preflight)"}
            </Button>
            <Button
              size="sm"
              color={preflightPassed ? "blue-gray" : "amber"}
              variant={preflightPassed ? "outlined" : "filled"}
              onClick={() => openConfirmModal({ kind: "REPAIR" })}
              className="flex items-center gap-2"
            >
              <WrenchScrewdriverIcon className="h-4 w-4" />
              2. Repair Locations, Bridges &amp; Reconcile
            </Button>
            <Link to="/dashboard/mapping/readiness-matrix">
              <Button size="sm" variant="outlined" color="blue-gray" className="flex items-center gap-1">
                <ServerStackIcon className="h-4 w-4" /> Readiness Matrix
              </Button>
            </Link>
            <Button size="sm" variant="text" color="blue-gray" onClick={reloadAll}>
              <ArrowPathIcon className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {(blockingReasons.length > 0 || warnings.length > 0) && (
          <div className="mt-3 grid grid-cols-1 lg:grid-cols-2 gap-3 rounded-lg bg-white/80 p-3 text-xs text-blue-gray-900">
            <div>
              <p className="font-bold text-red-700 mb-1">
                Preflight Blockers ({blockingReasons.length})
              </p>
              {blockingReasons.length === 0 ? (
                <p className="text-green-700 font-medium">Zero blocking issues on Target CHA.</p>
              ) : (
                <ul className="list-disc pl-4 space-y-0.5 text-red-800">
                  {blockingReasons.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              )}
              {(locGaps.cities_missing_loc_map > 0 ||
                locGaps.areas_missing_loc_map > 0 ||
                bridgeGaps.missing_bridge_pairs > 0 ||
                drift.stale_synced_affiliate_products > 0) && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Chip size="sm" variant="ghost" color="red" value={`Missing City Map: ${fmt(locGaps.cities_missing_loc_map)}`} />
                  <Chip size="sm" variant="ghost" color="red" value={`Missing Area Map: ${fmt(locGaps.areas_missing_loc_map)}`} />
                  <Chip size="sm" variant="ghost" color="orange" value={`Missing Bridges: ${fmt(bridgeGaps.missing_bridge_pairs)}`} />
                  <Chip size="sm" variant="ghost" color="purple" value={`Tracking Drift (Aff): ${fmt(drift.stale_synced_affiliate_products)}`} />
                </div>
              )}
            </div>
            <div>
              <p className="font-bold text-blue-gray-800 mb-1">
                Environment Notes ({warnings.length})
              </p>
              {warnings.length === 0 ? (
                <p className="text-blue-gray-600">Clean environment state.</p>
              ) : (
                <ul className="list-disc pl-4 space-y-0.5 text-blue-gray-800">
                  {warnings.map((w, i) => (
                    <li key={i}>{w}</li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}
      </Alert>

      {actionMessage && (
        <Alert
          color={
            actionMessage.type === "success"
              ? "green"
              : actionMessage.type === "amber"
              ? "amber"
              : "red"
          }
          dismissible={{ onClose: () => setActionMessage(null) }}
        >
          {actionMessage.text}
        </Alert>
      )}

      {/* KPI Cards Deck */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              CHA Live Listings
            </Typography>
            <Typography variant="h4" color="blue-gray" className="mt-1 font-bold">
              {fmt(overview?.cha_total_pages)}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-green-700 font-semibold">
              <CheckCircleIcon className="h-4 w-4" /> Catalog: {fmt(overview?.cha_total_catalog_items)} | Aff: {fmt(overview?.cha_total_affiliate_products)}
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Ready Unsynced Listings
            </Typography>
            <Typography variant="h4" color="indigo" className="mt-1 font-bold">
              {fmt(overview?.sync_ready_unsynced_listings)}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-indigo-700">
              <ShieldCheckIcon className="h-4 w-4" /> Tracked: {fmt(overview?.total_tracked)} | Mirrored: {fmt(overview?.cha_existing_pages_mirrored)}
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Ready Catalog Products
            </Typography>
            <Typography variant="h4" color="purple" className="mt-1 font-bold">
              {fmt(overview?.unsynced_ready_bridged_products ?? overview?.sync_ready_products)}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-purple-700">
              <EyeIcon className="h-4 w-4" /> Tracked Synced: {fmt(overview?.total_tracked_products ?? trackedProductsTotal)}
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Converted Affiliate Offers
            </Typography>
            <Typography variant="h4" color="teal" className="mt-1 font-bold">
              {fmt(affiliateStatus?.converted_offers)}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-teal-700">
              <CheckCircleIcon className="h-4 w-4" /> Tracked Synced: {fmt(overview?.synced_affiliate_products ?? affiliateStatus?.total_sent_tracked)}
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Locks &amp; Errors
            </Typography>
            <Typography variant="h4" color={(overview?.dead_letter_error_count ?? 0) > 0 ? "amber" : "green"} className="mt-1 font-bold">
              {fmt(overview?.locked_by_user_edits ?? 0)} / {fmt(overview?.dead_letter_error_count ?? 0)}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-blue-gray-700">
              <LockClosedIcon className="h-4 w-4" /> Edits Protected / DLQ Errors
            </div>
          </CardBody>
        </Card>
      </div>

      {/* Dedicated 3-Lane Click-to-Sync Controls */}
      <Card className="border border-blue-gray-100 shadow-sm">
        <CardHeader floated={false} shadow={false} className="rounded-none pb-2 pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <Typography variant="h5" color="blue-gray" className="font-bold">
                One-Click Dedicated Destination Sync Launcher
              </Typography>
              <Typography variant="small" color="gray">
                Sync each clean Gold pool to its exact CityHangaround table with async progress tracking and JWT + phrase approval.
              </Typography>
            </div>
            {!preflightPassed && (
              <Chip
                size="sm"
                color="red"
                variant="ghost"
                value="Run Step 1 Preflight (and Step 2 Repair if needed) to unlock"
              />
            )}
          </div>
        </CardHeader>
        <CardBody className="grid grid-cols-1 lg:grid-cols-3 gap-4 pt-2">
          {/* Lane 1: Listings */}
          <div className="rounded-xl border border-indigo-100 bg-indigo-50/20 p-4 flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-center justify-between">
                <Typography variant="h6" color="indigo" className="font-bold">
                  1. Business Listings
                </Typography>
                <Chip size="sm" variant="ghost" color="indigo" value="public.pages" />
              </div>
              <Typography variant="small" className="text-blue-gray-700 mt-1">
                Clean verified listings with full area/location hierarchy under <code>cityhangaround@gmail.com</code>.
              </Typography>
              <div className="mt-2 text-xs text-blue-gray-800 space-y-0.5">
                <div>Ready Unsynced: <strong>{fmt(overview?.sync_ready_unsynced_listings)}</strong></div>
                <div>Live on CHA: <strong>{fmt(overview?.cha_total_pages)}</strong></div>
              </div>
            </div>
            <div className="space-y-2">
              <label className="block text-xs font-semibold text-blue-gray-700">
                Batch Size
                <select
                  className="mt-1 w-full rounded-lg border border-blue-gray-200 bg-white px-2.5 py-2 text-sm"
                  value={laneLimits.LISTINGS}
                  onChange={(e) =>
                    setLaneLimits((prev) => ({ ...prev, LISTINGS: Number(e.target.value) }))
                  }
                >
                  {LANE_OPTIONS.LISTINGS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
              <Button
                fullWidth
                color="indigo"
                disabled={!preflightPassed}
                onClick={() =>
                  openConfirmModal({
                    kind: "JOB",
                    jobType: "LISTINGS",
                    limit: laneLimits.LISTINGS,
                    destination: "public.pages + page_category_mapping",
                  })
                }
                className="flex items-center justify-center gap-2"
              >
                <PlayIcon className="h-4 w-4" /> Sync Listings ({fmt(laneLimits.LISTINGS)})
              </Button>
            </div>
          </div>

          {/* Lane 2: Catalog Products */}
          <div className="rounded-xl border border-purple-100 bg-purple-50/20 p-4 flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-center justify-between">
                <Typography variant="h6" color="purple" className="font-bold">
                  2. Catalog Products
                </Typography>
                <Chip size="sm" variant="ghost" color="purple" value="public.catalog_items" />
              </div>
              <Typography variant="small" className="text-blue-gray-700 mt-1">
                Bridged products for Website Suggested Search (strictly business-category scoped).
              </Typography>
              <div className="mt-2 text-xs text-blue-gray-800 space-y-0.5">
                <div>Ready Bridged: <strong>{fmt(overview?.unsynced_ready_bridged_products ?? overview?.sync_ready_products)}</strong></div>
                <div>Live on CHA: <strong>{fmt(overview?.cha_total_catalog_items)}</strong></div>
              </div>
            </div>
            <div className="space-y-2">
              <label className="block text-xs font-semibold text-blue-gray-700">
                Batch Size
                <select
                  className="mt-1 w-full rounded-lg border border-blue-gray-200 bg-white px-2.5 py-2 text-sm"
                  value={laneLimits.CATALOG_PRODUCTS}
                  onChange={(e) =>
                    setLaneLimits((prev) => ({
                      ...prev,
                      CATALOG_PRODUCTS: Number(e.target.value),
                    }))
                  }
                >
                  {LANE_OPTIONS.CATALOG_PRODUCTS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
              <Button
                fullWidth
                color="purple"
                disabled={!preflightPassed}
                onClick={() =>
                  openConfirmModal({
                    kind: "JOB",
                    jobType: "CATALOG_PRODUCTS",
                    limit: laneLimits.CATALOG_PRODUCTS,
                    destination: "public.catalog_items + page_category_product_category",
                  })
                }
                className="flex items-center justify-center gap-2"
              >
                <PlayIcon className="h-4 w-4" /> Sync Catalog ({fmt(laneLimits.CATALOG_PRODUCTS)})
              </Button>
            </div>
          </div>

          {/* Lane 3: Affiliate Products */}
          <div className="rounded-xl border border-teal-100 bg-teal-50/20 p-4 flex flex-col justify-between gap-3">
            <div>
              <div className="flex items-center justify-between">
                <Typography variant="h6" color="teal" className="font-bold">
                  3. Affiliate Products
                </Typography>
                <Chip size="sm" variant="ghost" color="teal" value="public.affiliate_products" />
              </div>
              <Typography variant="small" className="text-blue-gray-700 mt-1">
                Amazon converted offers (<code>tag=gadgetrevi0cc-21</code>). Auto-promotes missing parent catalog items.
              </Typography>
              <div className="mt-2 text-xs text-blue-gray-800 space-y-0.5">
                <div>Converted Pool: <strong>{fmt(affiliateStatus?.converted_offers)}</strong></div>
                <div>Live on CHA: <strong>{fmt(overview?.cha_total_affiliate_products)}</strong></div>
              </div>
            </div>
            <div className="space-y-2">
              <label className="block text-xs font-semibold text-blue-gray-700">
                Batch Size
                <select
                  className="mt-1 w-full rounded-lg border border-blue-gray-200 bg-white px-2.5 py-2 text-sm"
                  value={laneLimits.AFFILIATE_PRODUCTS}
                  onChange={(e) =>
                    setLaneLimits((prev) => ({
                      ...prev,
                      AFFILIATE_PRODUCTS: Number(e.target.value),
                    }))
                  }
                >
                  {LANE_OPTIONS.AFFILIATE_PRODUCTS.map((opt) => (
                    <option key={opt.value} value={opt.value}>
                      {opt.label}
                    </option>
                  ))}
                </select>
              </label>
              <div className="flex gap-2">
                <Button size="sm" variant="outlined" color="teal" onClick={handleAffiliateDryRun} className="shrink-0">
                  Dry-Run
                </Button>
                <Button
                  fullWidth
                  color="teal"
                  disabled={!preflightPassed}
                  onClick={() =>
                    openConfirmModal({
                      kind: "JOB",
                      jobType: "AFFILIATE_PRODUCTS",
                      limit: laneLimits.AFFILIATE_PRODUCTS,
                      destination: "public.affiliate_products (+ parent catalog_items)",
                    })
                  }
                  className="flex items-center justify-center gap-2"
                >
                  <PlayIcon className="h-4 w-4" /> Sync Affiliates ({fmt(laneLimits.AFFILIATE_PRODUCTS)})
                </Button>
              </div>
            </div>
          </div>
        </CardBody>
      </Card>

      {/* Async Job Queue & Live Progress Monitor */}
      {jobs.length > 0 && (
        <Card className="border border-blue-gray-100 shadow-sm">
          <CardHeader floated={false} shadow={false} className="rounded-none pb-2 pt-3">
            <div className="flex items-center justify-between">
              <Typography variant="h6" color="blue-gray" className="font-bold">
                Live Sync Job Queue &amp; Progress
              </Typography>
              <Chip
                size="sm"
                color={hasActiveJob ? "blue" : "green"}
                value={hasActiveJob ? "LIVE POLLING (2.5s)" : "IDLE"}
              />
            </div>
          </CardHeader>
          <CardBody className="space-y-3 pt-2">
            {jobs.slice(0, 5).map((job) => {
              const active = ["QUEUED", "RUNNING", "STOPPING"].includes(job.status);
              const chipColor =
                job.status === "COMPLETED"
                  ? "green"
                  : job.status === "FAILED"
                  ? "red"
                  : job.status === "STOPPED" || job.status === "COMPLETED_WITH_ERRORS"
                  ? "amber"
                  : "blue";
              return (
                <div key={job.job_id} className="rounded-lg border border-blue-gray-100 p-3 bg-blue-gray-50/30 space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <Chip size="sm" color={chipColor} value={job.status} />
                      <Typography variant="small" className="font-bold text-blue-gray-900">
                        {job.job_type}
                      </Typography>
                      <span className="font-mono text-xs text-gray-500">
                        {job.job_id.slice(0, 8)} • {job.target_label}
                      </span>
                    </div>
                    <div className="flex items-center gap-3 text-xs">
                      <span>Synced: <strong className="text-green-700">{fmt(job.synced)}</strong></span>
                      <span>Failed: <strong className="text-red-700">{fmt(job.failed)}</strong></span>
                      {job.catalog_promoted > 0 && (
                        <span>Catalog Promoted: <strong className="text-purple-700">{fmt(job.catalog_promoted)}</strong></span>
                      )}
                      {active && (
                        <Button
                          size="sm"
                          color="red"
                          variant="outlined"
                          onClick={() => handleCancelJob(job.job_id)}
                          className="flex items-center gap-1 py-1 px-2"
                        >
                          <StopIcon className="h-3.5 w-3.5" /> Stop
                        </Button>
                      )}
                    </div>
                  </div>
                  <Progress
                    value={Number(job.progress_pct || 0)}
                    color={chipColor === "red" ? "red" : chipColor === "green" ? "green" : "indigo"}
                    size="sm"
                  />
                  <div className="flex flex-wrap justify-between text-xs text-blue-gray-600">
                    <span>{job.current_phase || job.last_message || "—"}</span>
                    <span>
                      {Number(job.progress_pct || 0).toFixed(1)}% ({fmt(job.processed)} / {fmt(job.total_candidates || job.requested_limit)})
                    </span>
                  </div>
                </div>
              );
            })}
          </CardBody>
        </Card>
      )}

      {/* Main Inspector Tabs Container */}
      <Card className="border border-blue-gray-100 shadow-sm">
        <CardHeader floated={false} shadow={false} className="rounded-none pb-2 pt-2">
          <div>
            <Typography variant="h5" color="blue-gray" className="font-bold">
              CityHangaround Sync Mission Control
            </Typography>
            <Typography variant="small" color="gray" className="mt-1 font-normal">
              Inspect staged records, review real-time alerts, monitor two-way locks, and view live audit trails.
            </Typography>
          </div>
        </CardHeader>
        <CardBody className="px-4 pb-6 pt-2">
          <Tabs value={activeTab}>
            <TabsHeader className="bg-blue-gray-50/50 p-1">
              <Tab value="staged" onClick={() => setActiveTab("staged")}>
                <div className="flex items-center gap-2 font-semibold">
                  <ServerStackIcon className="h-4 w-4" />
                  Staged Batch ({fmt(overview?.staged_pages_count ?? 0)})
                </div>
              </Tab>
              <Tab value="tracked" onClick={() => setActiveTab("tracked")}>
                <div className="flex items-center gap-2 font-semibold">
                  <ShieldCheckIcon className="h-4 w-4" />
                  Tracked Listings ({trackedListings.length})
                </div>
              </Tab>
              <Tab value="products" onClick={() => setActiveTab("products")}>
                <div className="flex items-center gap-2 font-semibold">
                  <CheckCircleIcon className="h-4 w-4 text-purple-600" />
                  Synced Products ({fmt(overview?.total_tracked_products ?? trackedProductsTotal)})
                </div>
              </Tab>
              <Tab value="alerts" onClick={() => setActiveTab("alerts")}>
                <div className="flex items-center gap-2 font-semibold">
                  <BellAlertIcon className="h-4 w-4 text-orange-500" />
                  Vendor Edit Alerts ({alerts.length})
                </div>
              </Tab>
              <Tab value="logs" onClick={() => setActiveTab("logs")}>
                <div className="flex items-center gap-2 font-semibold">
                  <CommandLineIcon className="h-4 w-4" />
                  Audit Ledger &amp; History
                </div>
              </Tab>
              <Tab value="affiliate" onClick={() => setActiveTab("affiliate")}>
                <div className="flex items-center gap-2 font-semibold">
                  <CheckCircleIcon className="h-4 w-4 text-green-600" />
                  Affiliate Sync ({affiliateStatus?.total_sent_tracked ?? 0})
                </div>
              </Tab>
            </TabsHeader>
            <TabsBody>
              {/* TAB 1: STAGED BATCH INSPECTOR */}
              <TabPanel value="staged" className="px-0 py-4">
                <div className="mb-4 flex items-center justify-between">
                  <Typography variant="small" className="text-gray-600">
                    Showing {stagedItems.length} records staged in local schema <code>gold_mart.staged_pages</code>.
                  </Typography>
                  <Chip size="sm" variant="ghost" color="amber" value="Gated: Validated Sample Preview" />
                </div>
                <div className="overflow-x-auto rounded-lg border border-blue-gray-100">
                  <table className="w-full min-w-max table-auto text-left text-sm">
                    <thead>
                      <tr className="bg-blue-gray-50/50 text-blue-gray-700">
                        <th className="p-3 font-semibold">Staged ID</th>
                        <th className="p-3 font-semibold">Source ID</th>
                        <th className="p-3 font-semibold">Business Title</th>
                        <th className="p-3 font-semibold">Mapped Category</th>
                        <th className="p-3 font-semibold">City Slug</th>
                        <th className="p-3 font-semibold">Validation Status</th>
                        <th className="p-3 font-semibold">Sync Status</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-blue-gray-50">
                      {stagedItems.map((item) => (
                        <tr key={item.staged_id} className="hover:bg-blue-gray-50/20">
                          <td className="p-3 font-mono text-xs">{item.staged_id}</td>
                          <td className="p-3 font-mono text-xs text-blue-600">{item.source_id}</td>
                          <td className="p-3 font-medium text-blue-gray-900">{item.title}</td>
                          <td className="p-3">
                            <Chip size="sm" variant="ghost" color="blue" value={item.category_name || "Services"} />
                          </td>
                          <td className="p-3 font-mono text-xs text-gray-500">{item.item_slug}</td>
                          <td className="p-3">
                            <Chip
                              size="sm"
                              variant="ghost"
                              color={item.validation_status === "VALID" ? "green" : "red"}
                              value={item.validation_status}
                            />
                          </td>
                          <td className="p-3">
                            <Chip size="sm" variant="outlined" color="amber" value={item.sync_status} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </TabPanel>

              {/* TAB 2: TRACKED LISTINGS & LOCKS */}
              <TabPanel value="tracked" className="px-0 py-4">
                <div className="overflow-x-auto rounded-lg border border-blue-gray-100">
                  <table className="w-full min-w-max table-auto text-left text-sm">
                    <thead>
                      <tr className="bg-blue-gray-50/50 text-blue-gray-700">
                        <th className="p-3 font-semibold">CHA Page ID</th>
                        <th className="p-3 font-semibold">Title</th>
                        <th className="p-3 font-semibold">Linked User</th>
                        <th className="p-3 font-semibold">Ownership Status</th>
                        <th className="p-3 font-semibold">Protection State</th>
                        <th className="p-3 font-semibold">Locked Fields</th>
                        <th className="p-3 font-semibold">Last CHA Update</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-blue-gray-50">
                      {trackedListings.map((t) => (
                        <tr key={t.sync_id} className="hover:bg-blue-gray-50/20">
                          <td className="p-3 font-mono font-bold text-indigo-700">{t.cha_page_id}</td>
                          <td className="p-3 font-medium text-blue-gray-900">{t.title}</td>
                          <td className="p-3 font-mono text-xs text-gray-600">
                            {t.user_email || (t.user_id === 1 ? "cityhangaround@gmail.com" : t.user_id === 888 ? "ankit@gmail.com" : `user:${t.user_id}`)} (ID: {t.user_id})
                          </td>
                          <td className="p-3">
                            <Chip size="sm" variant="ghost" color="amber" value={t.ownership_status} />
                          </td>
                          <td className="p-3">
                            <Chip
                              size="sm"
                              variant="filled"
                              color={t.is_manually_edited ? "orange" : "teal"}
                              value={t.protection_status}
                            />
                          </td>
                          <td className="p-3 font-mono text-xs text-red-600">
                            {t.locked_fields?.join(", ") || "None (Auto-protect)"}
                          </td>
                          <td className="p-3 text-xs text-gray-500">
                            {new Date(t.last_cha_updated_at || Date.now()).toLocaleString()}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </TabPanel>

              {/* TAB 2B: SYNCED CATALOG PRODUCTS */}
              <TabPanel value="products" className="px-0 py-4">
                <div className="mb-3 text-xs text-gray-600">
                  Showing latest {trackedProducts.length} of {fmt(trackedProductsTotal)} synced products in <code>gold_mart.synced_catalog_items</code>.
                </div>
                <div className="overflow-x-auto rounded-lg border border-blue-gray-100">
                  <table className="w-full min-w-max table-auto text-left text-sm">
                    <thead>
                      <tr className="bg-blue-gray-50/50 text-blue-gray-700">
                        <th className="p-3 font-semibold">CHA Item ID</th>
                        <th className="p-3 font-semibold">Source Product ID</th>
                        <th className="p-3 font-semibold">Product Name Key</th>
                        <th className="p-3 font-semibold">CHA Category ID</th>
                        <th className="p-3 font-semibold">Status</th>
                        <th className="p-3 font-semibold">Last Synced</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-blue-gray-50">
                      {trackedProducts.length === 0 ? (
                        <tr>
                          <td colSpan="6" className="p-6 text-center text-gray-500">
                            No synced catalog products recorded yet.
                          </td>
                        </tr>
                      ) : (
                        trackedProducts.map((p) => (
                          <tr key={p.sync_id} className="hover:bg-blue-gray-50/20">
                            <td className="p-3 font-mono font-bold text-purple-700">{p.cha_catalog_item_id}</td>
                            <td className="p-3 font-mono text-xs text-blue-600">{p.source_product_id ?? "—"}</td>
                            <td className="p-3 font-medium text-blue-gray-900 max-w-md truncate">{p.name_key}</td>
                            <td className="p-3 font-mono text-xs">{p.category_id}{p.subcategory_id ? ` / ${p.subcategory_id}` : ""}</td>
                            <td className="p-3"><Chip size="sm" variant="ghost" color="green" value={p.status || "Active"} /></td>
                            <td className="p-3 text-xs text-gray-500">
                              {p.last_synced_at ? new Date(p.last_synced_at).toLocaleString() : "—"}
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </TabPanel>

              {/* TAB 3: REVERSE SYNC ALERTS */}
              <TabPanel value="alerts" className="px-0 py-4">
                <div className="overflow-x-auto rounded-lg border border-blue-gray-100">
                  <table className="w-full min-w-max table-auto text-left text-sm">
                    <thead>
                      <tr className="bg-blue-gray-50/50 text-blue-gray-700">
                        <th className="p-3 font-semibold">Log ID</th>
                        <th className="p-3 font-semibold">CHA Page ID</th>
                        <th className="p-3 font-semibold">Event Type</th>
                        <th className="p-3 font-semibold">Field Modified</th>
                        <th className="p-3 font-semibold">Old Value</th>
                        <th className="p-3 font-semibold">New Value from CityHangaround</th>
                        <th className="p-3 font-semibold">Detected At</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-blue-gray-50">
                      {alerts.length === 0 ? (
                        <tr>
                          <td colSpan="7" className="p-6 text-center text-gray-500">
                            No modifications detected yet. All listing details match live site.
                          </td>
                        </tr>
                      ) : (
                        alerts.map((a) => (
                          <tr key={a.log_id} className="hover:bg-blue-gray-50/20">
                            <td className="p-3 font-mono text-xs">{a.log_id}</td>
                            <td className="p-3 font-mono font-bold text-indigo-700">{a.cha_page_id}</td>
                            <td className="p-3">
                              <Chip size="sm" color="amber" value={a.event_type} />
                            </td>
                            <td className="p-3 font-mono text-xs text-blue-gray-900 font-semibold">{a.field_name}</td>
                            <td className="p-3 text-xs text-red-600 line-through max-w-xs truncate">{a.old_value || "(empty)"}</td>
                            <td className="p-3 text-xs text-green-700 font-bold max-w-xs truncate">{a.new_value}</td>
                            <td className="p-3 text-xs text-gray-500">{new Date(a.detected_at).toLocaleString()}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </TabPanel>

              {/* TAB 4: AUDIT LEDGER */}
              <TabPanel value="logs" className="px-0 py-4">
                <div className="overflow-x-auto rounded-lg border border-blue-gray-100">
                  <table className="w-full min-w-max table-auto text-left text-sm">
                    <thead>
                      <tr className="bg-blue-gray-50/50 text-blue-gray-700">
                        <th className="p-3 font-semibold">Batch ID</th>
                        <th className="p-3 font-semibold">Batch Name</th>
                        <th className="p-3 font-semibold">Target Table</th>
                        <th className="p-3 font-semibold">Total Staged</th>
                        <th className="p-3 font-semibold">Total Valid</th>
                        <th className="p-3 font-semibold">Total Synced</th>
                        <th className="p-3 font-semibold">Status</th>
                        <th className="p-3 font-semibold">Finished At</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-blue-gray-50">
                      {logs.map((l) => (
                        <tr key={l.batch_id} className="hover:bg-blue-gray-50/20">
                          <td className="p-3 font-mono text-xs">{l.batch_id}</td>
                          <td className="p-3 font-semibold text-blue-gray-900">{l.batch_name}</td>
                          <td className="p-3 font-mono text-xs">{l.target_table}</td>
                          <td className="p-3">{l.total_staged?.toLocaleString()}</td>
                          <td className="p-3 font-bold text-green-700">{l.total_valid?.toLocaleString()}</td>
                          <td className="p-3 font-bold text-indigo-700">{(l.total_synced ?? 0).toLocaleString()}</td>
                          <td className="p-3">
                            <Chip size="sm" variant="ghost" color={l.status === "COMPLETED" ? "green" : "amber"} value={l.status} />
                          </td>
                          <td className="p-3 text-xs text-gray-500">
                            {l.finished_at ? new Date(l.finished_at).toLocaleString() : "—"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </TabPanel>

              {/* TAB 5: AFFILIATE PRODUCTS SYNC STATUS */}
              <TabPanel value="affiliate" className="px-0 py-4 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <Typography variant="small" className="text-gray-600">
                    Track E2 two-way affiliate sync to <code>CHA_URL.public.affiliate_products</code>.
                  </Typography>
                  <Button size="sm" color="blue" variant="outlined" onClick={handleAffiliateDryRun}>
                    Run Dry-Run Preview (25)
                  </Button>
                </div>

                <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                  <div className="rounded-lg border border-blue-gray-100 p-3 bg-blue-gray-50/30">
                    <Typography variant="small" color="gray">Converted Offers</Typography>
                    <Typography variant="h5" color="blue-gray">
                      {affiliateStatus?.converted_offers?.toLocaleString() ?? "—"}
                    </Typography>
                  </div>
                  <div className="rounded-lg border border-blue-gray-100 p-3 bg-blue-gray-50/30">
                    <Typography variant="small" color="gray">Eligible (Catalog Linked)</Typography>
                    <Typography variant="h5" color="blue">
                      {affiliateStatus?.eligible_with_catalog_item?.toLocaleString() ?? "—"}
                    </Typography>
                  </div>
                  <div className="rounded-lg border border-blue-gray-100 p-3 bg-green-50/40">
                    <Typography variant="small" color="gray">Tracked Sent (SYNCED)</Typography>
                    <Typography variant="h5" color="green">
                      {affiliateStatus?.total_sent_tracked?.toLocaleString() ?? "0"}
                    </Typography>
                  </div>
                  <div className="rounded-lg border border-blue-gray-100 p-3 bg-indigo-50/40">
                    <Typography variant="small" color="gray">Live CHA Amazon / Total</Typography>
                    <Typography variant="h5" color="indigo">
                      {affiliateStatus?.cha_live_amazon_affiliate_products ?? "—"} / {affiliateStatus?.cha_live_total_affiliate_products ?? "—"}
                    </Typography>
                  </div>
                </div>

                {affiliateStatus?.stage_counts && Object.keys(affiliateStatus.stage_counts).length > 0 && (
                  <div className="flex flex-wrap items-center gap-2">
                    <Typography variant="small" className="font-semibold text-blue-gray-700">Stages:</Typography>
                    {Object.entries(affiliateStatus.stage_counts).map(([stage, count]) => (
                      <Chip key={stage} size="sm" variant="ghost" color="blue" value={`${stage}: ${count}`} />
                    ))}
                  </div>
                )}

                {affiliatePreview && (
                  <Alert color="blue" variant="ghost">
                    Dry-run scanned {affiliatePreview.scanned}: {affiliatePreview.eligible} eligible, {affiliatePreview.rejected_count} rejected.
                  </Alert>
                )}

                <div className="overflow-x-auto rounded-lg border border-blue-gray-100">
                  <table className="w-full min-w-max table-auto text-left text-sm">
                    <thead>
                      <tr className="bg-blue-gray-50/50 text-blue-gray-700">
                        <th className="p-3 font-semibold">Batch Name</th>
                        <th className="p-3 font-semibold">Scanned</th>
                        <th className="p-3 font-semibold">Valid</th>
                        <th className="p-3 font-semibold">Synced</th>
                        <th className="p-3 font-semibold">Failed</th>
                        <th className="p-3 font-semibold">Status</th>
                        <th className="p-3 font-semibold">Finished At</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-blue-gray-50">
                      {(affiliateStatus?.recent_batches || []).map((b) => (
                        <tr key={b.batch_name} className="hover:bg-blue-gray-50/20">
                          <td className="p-3 font-mono text-xs">{b.batch_name}</td>
                          <td className="p-3">{b.total_staged}</td>
                          <td className="p-3">{b.total_valid}</td>
                          <td className="p-3 font-bold text-green-700">{b.total_synced}</td>
                          <td className="p-3 text-red-600">{b.total_failed}</td>
                          <td className="p-3">
                            <Chip size="sm" variant="ghost" color={b.status === "COMPLETED" ? "green" : "amber"} value={b.status} />
                          </td>
                          <td className="p-3 text-xs text-gray-500">
                            {b.finished_at ? new Date(b.finished_at).toLocaleString() : "—"}
                          </td>
                        </tr>
                      ))}
                      {(!affiliateStatus?.recent_batches || affiliateStatus.recent_batches.length === 0) && (
                        <tr>
                          <td colSpan={7} className="p-4 text-center text-gray-500">
                            No affiliate sync batches recorded yet.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </TabPanel>
            </TabsBody>
          </Tabs>
        </CardBody>
      </Card>

      {/* Confirmation Dialog for Repair & Sync Launches */}
      <Dialog open={Boolean(pendingAction)} handler={() => setPendingAction(null)}>
        <DialogHeader className="text-red-700 flex items-center gap-2">
          <ExclamationTriangleIcon className="h-6 w-6" />{" "}
          {pendingAction?.kind === "REPAIR"
            ? "Confirm Target CHA Repair & Reconciliation"
            : `Confirm ${pendingAction?.jobType || ""} Live Sync`}
        </DialogHeader>
        <DialogBody divider className="flex flex-col gap-4">
          {pendingAction?.kind === "REPAIR" ? (
            <Typography variant="paragraph" className="text-gray-700">
              This will backfill missing <code>locations</code> / <code>location_migration_map</code> links,
              insert verified <code>page_category_product_category</code> bridges on{" "}
              <strong>{chaTarget.target_label || "Target CHA"}</strong>, refresh <code>ref_cha</code> mirrors,
              and reconcile <code>testpostgrey</code> sync tracking against actual rows on the target database.
            </Typography>
          ) : (
            <div className="space-y-2 text-sm text-gray-700">
              <p>
                Target Database: <strong>{chaTarget.target_label || "Active CHA"}</strong>
              </p>
              <p>
                Action: Sync up to <strong>{fmt(pendingAction?.limit)}</strong>{" "}
                <strong>{pendingAction?.jobType}</strong> into <code>{pendingAction?.destination}</code>.
              </p>
            </div>
          )}
          <div className="bg-gray-50 p-3 rounded border text-xs text-gray-600">
            Type <span className="font-bold text-red-600">APPROVE_SYNC_BATCH</span> below to authorize:
          </div>
          <Input
            label="Confirmation Phrase"
            value={confirmInput}
            onChange={(e) => setConfirmInput(e.target.value)}
            placeholder="APPROVE_SYNC_BATCH"
          />
        </DialogBody>
        <DialogFooter className="flex gap-2">
          <Button variant="text" color="blue-gray" onClick={() => setPendingAction(null)}>
            Cancel
          </Button>
          <Button
            color="red"
            disabled={confirmInput !== "APPROVE_SYNC_BATCH" || submitting}
            onClick={handleConfirmExecute}
          >
            {submitting ? "Starting..." : "Authorize & Start Job"}
          </Button>
        </DialogFooter>
      </Dialog>
    </div>
  );
}
