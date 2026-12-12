import React, { useState, useEffect } from "react";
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
} from "@heroicons/react/24/solid";
import api from "../../configs/api";

export default function SyncControlCenter() {
  const [activeTab, setActiveTab] = useState("staged");
  const [overview, setOverview] = useState(null);
  const [stagedItems, setStagedItems] = useState([]);
  const [alerts, setAlerts] = useState([]);
  const [logs, setLogs] = useState([]);
  const [trackedListings, setTrackedListings] = useState([]);
  const [trackedProducts, setTrackedProducts] = useState([]);
  const [trackedProductsTotal, setTrackedProductsTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [approvalModalOpen, setApprovalModalOpen] = useState(false);
  const [confirmInput, setConfirmInput] = useState("");
  const [actionMessage, setActionMessage] = useState(null);

  const fetchOverview = async () => {
    try {
      const res = await api.get("/sync-control/overview");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setOverview(res.data.data);
      }
    } catch (err) {
      console.error("Failed to load sync overview", err);
    }
  };

  const fetchStaged = async () => {
    try {
      const res = await api.get("/sync-control/staged?limit=50");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setStagedItems(res.data.data.items || []);
      }
    } catch (err) {
      console.error("Failed to load staged items", err);
    }
  };

  const fetchAlerts = async () => {
    try {
      const res = await api.get("/sync-control/alerts");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setAlerts(res.data.data || []);
      }
    } catch (err) {
      console.error("Failed to load alerts", err);
    }
  };

  const fetchLogs = async () => {
    try {
      const res = await api.get("/sync-control/logs");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setLogs(res.data.data || []);
      }
    } catch (err) {
      console.error("Failed to load logs", err);
    }
  };

  const fetchTracked = async () => {
    try {
      const res = await api.get("/sync-control/tracked-listings");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setTrackedListings(res.data.data || []);
      }
    } catch (err) {
      console.error("Failed to load tracked listings", err);
    }
  };

  const fetchTrackedProducts = async () => {
    try {
      const res = await api.get("/sync-control/tracked-products?limit=200");
      if (res.data?.status === "success" || res.data?.status === "degraded") {
        setTrackedProducts(res.data.data?.items || []);
        setTrackedProductsTotal(res.data.data?.total || 0);
      }
    } catch (err) {
      console.error("Failed to load tracked products", err);
    }
  };

  const reloadAll = async () => {
    setLoading(true);
    await Promise.all([
      fetchOverview(),
      fetchStaged(),
      fetchAlerts(),
      fetchLogs(),
      fetchTracked(),
      fetchTrackedProducts(),
    ]);
    setLoading(false);
  };

  useEffect(() => {
    reloadAll();
    const interval = setInterval(reloadAll, 15000); // Poll every 15s
    return () => clearInterval(interval);
  }, []);

  const handleApproveBatch = async () => {
    if (confirmInput !== "APPROVE_SYNC_BATCH") {
      alert("Please type APPROVE_SYNC_BATCH exactly to confirm.");
      return;
    }
    try {
      const res = await api.post("/sync-control/approve-batch", {
        confirm_text: confirmInput,
        approved_by: "Lead Admin",
        user_id: 1,
      });
      if (res.data?.status === "success") {
        setActionMessage({
          type: "success",
          text: res.data.message || "Batch approved and processed successfully!",
        });
        setApprovalModalOpen(false);
        setConfirmInput("");
        reloadAll();
      }
    } catch (err) {
      setActionMessage({
        type: "error",
        text: err?.response?.data?.message || err.message,
      });
    }
  };

  return (
    <div className="mt-6 mb-8 flex flex-col gap-6">
      {/* Top Banner: Strict Security & Zero Sync Without Approval */}
      <Alert
        color="amber"
        icon={<LockClosedIcon className="h-6 w-6 text-amber-900" />}
        className="border-l-4 border-amber-600 bg-amber-50 font-medium text-amber-900 shadow-sm"
      >
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div>
            <Typography variant="h6" color="amber" className="font-bold">
              STRICT EXECUTIVE APPROVAL GATEWAY ACTIVE
            </Typography>
            <Typography variant="small" className="text-amber-800">
              Zero records will ever sync to CityHangaround without your explicit confirmation.
              All incoming listings are held in staging until manually approved. Two-way detail protection is active.
            </Typography>
          </div>
          <div className="flex flex-wrap items-center gap-2 self-start md:self-auto">
            <Link to="/dashboard/mapping/readiness-matrix">
              <Button
                size="sm"
                variant="outlined"
                color="amber"
                className="flex items-center gap-2 border-amber-700 text-amber-900"
              >
                <ServerStackIcon className="h-4 w-4" /> View Data Readiness Matrix
              </Button>
            </Link>
            <Button
              size="sm"
              color="amber"
              className="flex items-center gap-2 bg-amber-700 text-white"
              onClick={reloadAll}
            >
              <ArrowPathIcon className="h-4 w-4" /> Refresh Status
            </Button>
          </div>
        </div>
      </Alert>

      {actionMessage && (
        <Alert
          color={actionMessage.type === "success" ? "green" : "red"}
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
              CityHangaround Total Listings
            </Typography>
            <Typography variant="h4" color="blue-gray" className="mt-1 font-bold">
              {overview?.cha_total_pages != null ? overview.cha_total_pages.toLocaleString("en-US") : "—"}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-green-600 font-semibold">
              <CheckCircleIcon className="h-4 w-4" /> Catalog Items: {(overview?.cha_total_catalog_items ?? 0).toLocaleString("en-US")}
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Synced & Tracked Listings
            </Typography>
            <Typography variant="h4" color="indigo" className="mt-1 font-bold">
              {(overview?.total_tracked ?? trackedListings.length).toLocaleString("en-US")}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-indigo-600">
              <ShieldCheckIcon className="h-4 w-4" /> Default: {overview?.default_admin_email || "cityhangaround@gmail.com"}
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Locked by User Edits
            </Typography>
            <Typography variant="h4" color="orange" className="mt-1 font-bold">
              {(overview?.locked_by_user_edits ?? 0).toLocaleString("en-US")}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-orange-700">
              <LockClosedIcon className="h-4 w-4" /> Forward Overwrite Blocked
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Synced Catalog Products
            </Typography>
            <Typography variant="h4" color="purple" className="mt-1 font-bold">
              {(overview?.total_tracked_products ?? trackedProductsTotal).toLocaleString("en-US")}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-purple-700">
              <EyeIcon className="h-4 w-4" /> Live Suggested Bridge Active
            </div>
          </CardBody>
        </Card>

        <Card className="border border-blue-gray-100 shadow-sm">
          <CardBody className="p-4">
            <Typography variant="small" className="font-medium text-blue-gray-600">
              Dead-Letter Queue
            </Typography>
            <Typography variant="h4" color={(overview?.dead_letter_error_count ?? 0) > 0 ? "amber" : "green"} className="mt-1 font-bold">
              {(overview?.dead_letter_error_count ?? 0).toLocaleString("en-US")}
            </Typography>
            <div className="mt-2 flex items-center gap-1 text-xs text-blue-gray-700">
              <CheckCircleIcon className="h-4 w-4" /> Staged: {(overview?.staged_pages_count ?? 0).toLocaleString("en-US")}
            </div>
          </CardBody>
        </Card>
      </div>

      {/* Main Tabs Container */}
      <Card className="border border-blue-gray-100 shadow-sm">
        <CardHeader floated={false} shadow={false} className="rounded-none pb-2 pt-2">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
            <div>
              <Typography variant="h5" color="blue-gray" className="font-bold">
                CityHangaround Sync Mission Control
              </Typography>
              <Typography variant="small" color="gray" className="mt-1 font-normal">
                Inspect staged records, review real-time alerts, monitor two-way locks, and view live audit trails.
              </Typography>
            </div>
            {activeTab === "staged" && (
              <Button
                color="green"
                className="flex items-center gap-2 self-start md:self-auto bg-green-600 text-white shadow-md hover:bg-green-700"
                onClick={() => setApprovalModalOpen(true)}
              >
                <CheckCircleIcon className="h-5 w-5" /> Approve & Execute Batch
              </Button>
            )}
          </div>
        </CardHeader>
        <CardBody className="px-4 pb-6 pt-2">
          <Tabs value={activeTab}>
            <TabsHeader className="bg-blue-gray-50/50 p-1">
              <Tab value="staged" onClick={() => setActiveTab("staged")}>
                <div className="flex items-center gap-2 font-semibold">
                  <ServerStackIcon className="h-4 w-4" />
                  Staged Batch ({(overview?.staged_pages_count ?? 0).toLocaleString("en-US")})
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
                  Synced Products ({(overview?.total_tracked_products ?? trackedProductsTotal).toLocaleString("en-US")})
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
                  Audit Ledger & Run History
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
                  <Chip
                    size="sm"
                    variant="ghost"
                    color="amber"
                    value="Gated: Awaiting Executive Approval"
                  />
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
                  Showing latest {trackedProducts.length} of {trackedProductsTotal.toLocaleString("en-US")} synced products in <code>gold_mart.synced_catalog_items</code>.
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
            </TabsBody>
          </Tabs>
        </CardBody>
      </Card>

      {/* Confirmation Dialog for Executive Approval */}
      <Dialog open={approvalModalOpen} handler={() => setApprovalModalOpen(false)}>
        <DialogHeader className="text-red-700 flex items-center gap-2">
          <ExclamationTriangleIcon className="h-6 w-6" /> Confirm Executive Sync Approval
        </DialogHeader>
        <DialogBody divider className="flex flex-col gap-4">
          <Typography variant="paragraph" className="text-gray-700">
            You are about to approve the synchronization of validated staged records to CityHangaround.
            Anti-overwrite checks will run first. Any record with existing vendor edits will be automatically skipped.
          </Typography>
          <div className="bg-gray-50 p-3 rounded border text-xs text-gray-600">
            To prevent accidental synchronization, please type <span className="font-bold text-red-600">APPROVE_SYNC_BATCH</span> below:
          </div>
          <Input
            label="Confirmation Phrase"
            value={confirmInput}
            onChange={(e) => setConfirmInput(e.target.value)}
            placeholder="APPROVE_SYNC_BATCH"
          />
        </DialogBody>
        <DialogFooter className="flex gap-2">
          <Button variant="text" color="blue-gray" onClick={() => setApprovalModalOpen(false)}>
            Cancel
          </Button>
          <Button
            color="red"
            disabled={confirmInput !== "APPROVE_SYNC_BATCH"}
            onClick={handleApproveBatch}
          >
            Authorize & Execute Sync
          </Button>
        </DialogFooter>
      </Dialog>
    </div>
  );
}
