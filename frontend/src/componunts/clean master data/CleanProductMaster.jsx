import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  Button,
  Card,
  CardBody,
  Input,
  Spinner,
  Typography,
} from "@material-tailwind/react";
import api from "../../utils/Api";

const LIMIT = 20;
const DEFAULT_PLATFORMS = [
  { key: "Amazon", name: "Amazon" },
  { key: "Flipkart", name: "Flipkart" },
  { key: "Zepto", name: "Zepto" },
  { key: "Blinkit", name: "Blinkit" },
  { key: "DMart", name: "DMart" },
  { key: "BigBasket", name: "BigBasket" },
  { key: "IndiaMART", name: "IndiaMART" },
  { key: "JioMart", name: "JioMart" },
];

const money = (value) =>
  value == null ? "—" : `₹${Number(value).toFixed(2)}`;
const field = (value) => (value == null || value === "" ? "—" : value);
const errorText = (error, fallback) =>
  error.response?.data?.error || fallback;

function makeReviewDraft(review) {
  const incoming = review.source_payload || {};
  const variant = incoming.variant || {};
  return {
    brand: incoming.brand || "",
    model: variant.model || incoming.model || "",
    size: variant.size || incoming.size || "",
    pack_count: variant.pack_count || incoming.pack_count || "",
    color: variant.color || incoming.color || "",
    barcode: incoming.barcode || "",
    product_category_id: incoming.product_category_id || "",
  };
}

function variantSummary(product) {
  return [
    product.model,
    product.size,
    product.pack_count && `${product.pack_count} pack`,
    product.color,
  ]
    .filter(Boolean)
    .join(" · ") || "Variant details unavailable";
}

export default function CleanProductMaster() {
  const [tab, setTab] = useState("products");
  const [rows, setRows] = useState([]);
  const [reviews, setReviews] = useState([]);
  const [categories, setCategories] = useState([]);
  const [marketplaces, setMarketplaces] = useState(DEFAULT_PLATFORMS);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [search, setSearch] = useState("");
  const [platform, setPlatform] = useState("");
  const [category, setCategory] = useState("");
  const [multiOfferOnly, setMultiOfferOnly] = useState(false);
  const [stats, setStats] = useState(null);
  const [expanded, setExpanded] = useState(null);
  const [detail, setDetail] = useState(null);
  const [loading, setLoading] = useState(true);
  const [editingReview, setEditingReview] = useState(null);
  const [reviewDraft, setReviewDraft] = useState(null);
  const [resolvingReview, setResolvingReview] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [syncStatus, setSyncStatus] = useState(null);
  const [outboundPreview, setOutboundPreview] = useState(null);
  const [inboundPreview, setInboundPreview] = useState(null);
  const [syncBatchLimit, setSyncBatchLimit] = useState(50);
  const [syncOffset, setSyncOffset] = useState(0);
  const [syncBusy, setSyncBusy] = useState(false);

  const loadCatalogueSyncStatus = useCallback(async () => {
    try {
      const { data } = await api.get("/product-master/catalogue-sync/status");
      setSyncStatus(data || null);
    } catch (requestError) {
      setError(errorText(requestError, "Could not load catalogue sync progress."));
    }
  }, []);

  const previewOutboundBatch = async () => {
    setSyncBusy(true);
    setError("");
    setNotice("");
    try {
      const { data } = await api.get("/product-master/catalogue-sync/preview", {
        params: { limit: syncBatchLimit, offset: syncOffset },
      });
      setOutboundPreview(data);
    } catch (requestError) {
      setError(errorText(requestError, "Could not preview outbound batch."));
    } finally {
      setSyncBusy(false);
    }
  };

  const approveOutboundBatch = async () => {
    setSyncBusy(true);
    setError("");
    setNotice("");
    try {
      const { data } = await api.post("/product-master/catalogue-sync/outbound", {
        limit: syncBatchLimit,
        offset: syncOffset,
        dry_run: false,
      });
      setOutboundPreview(null);
      setNotice(
        `Outbound batch synced: ${data.synced_count || 0} synced (${data.updated_existing_count || 0} existing updated, ${data.skipped_locked || 0} locked skipped).`,
      );
      await loadCatalogueSyncStatus();
    } catch (requestError) {
      setError(errorText(requestError, "Could not run outbound batch sync."));
    } finally {
      setSyncBusy(false);
    }
  };

  const previewInboundBatch = async () => {
    setSyncBusy(true);
    setError("");
    setNotice("");
    try {
      const { data } = await api.get("/product-master/catalogue-sync/inbound-preview", {
        params: { limit: syncBatchLimit, offset: syncOffset },
      });
      setInboundPreview(data);
    } catch (requestError) {
      setError(errorText(requestError, "Could not preview inbound batch."));
    } finally {
      setSyncBusy(false);
    }
  };

  const approveInboundBatch = async () => {
    setSyncBusy(true);
    setError("");
    setNotice("");
    try {
      const { data } = await api.post("/product-master/catalogue-sync/inbound", {
        limit: syncBatchLimit,
        offset: syncOffset,
        dry_run: false,
      });
      setInboundPreview(null);
      setNotice(
        `Inbound batch captured: ${data.captured_count || 0} new captured, ${data.locked_modified_count || 0} modified locked, ${data.queued_review_count || 0} queued for review.`,
      );
      await loadCatalogueSyncStatus();
      loadProducts();
    } catch (requestError) {
      setError(errorText(requestError, "Could not capture inbound batch."));
    } finally {
      setSyncBusy(false);
    }
  };

  const loadProducts = useCallback(async () => {
    setLoading(true);
    try {
      const { data } = await api.get("/product-master/variants", {
        params: {
          page,
          limit: LIMIT,
          search,
          platform,
          product_category_id: category || undefined,
          multi_offer: multiOfferOnly ? "1" : undefined,
        },
      });
      setRows(data.data || []);
      setTotal(data.total_count || 0);
      setPages(data.total_pages || 1);
    } catch (requestError) {
      setError(errorText(requestError, "Could not load the product master."));
    } finally {
      setLoading(false);
    }
  }, [page, search, platform, category, multiOfferOnly]);

  const loadReviews = useCallback(async () => {
    try {
      const { data } = await api.get("/product-master/reviews", {
        params: { status: "PENDING" },
      });
      setReviews(data.data || []);
    } catch (requestError) {
      setError(errorText(requestError, "Could not load product reviews."));
    }
  }, []);

  useEffect(() => {
    loadProducts();
  }, [loadProducts]);

  useEffect(() => {
    loadReviews();
    api
      .get("/product-master/stats")
      .then((res) => setStats(res.data || null))
      .catch(() => {});
    Promise.allSettled([
      api.get("/product-master/categories"),
      api.get("/product-master/marketplaces"),
    ]).then(([categoryResult, marketplaceResult]) => {
      if (categoryResult.status === "fulfilled") {
        setCategories(categoryResult.value.data.data || []);
      } else {
        setError(
          errorText(
            categoryResult.reason,
            "Could not load HBD product categories.",
          ),
        );
      }

      if (marketplaceResult.status === "fulfilled") {
        const values = marketplaceResult.value.data.data || [];
        if (values.length) {
          setMarketplaces(
            values.map((item) => ({ key: item.key, name: item.name })),
          );
        }
      } else {
        setError(
          errorText(
            marketplaceResult.reason,
            "Could not load marketplace filters.",
          ),
        );
      }
    });
  }, [loadReviews]);

  useEffect(() => {
    setPage(1);
    setExpanded(null);
    setDetail(null);
  }, [search, platform, category, multiOfferOnly]);

  const categoryPath = useMemo(
    () => new Map(categories.map((item) => [item.id, item.category_path || item.path])),
    [categories],
  );

  const toggleDetails = async (row) => {
    if (expanded === row.master_id) {
      setExpanded(null);
      setDetail(null);
      return;
    }
    setExpanded(row.master_id);
    setDetail(null);
    try {
      const { data } = await api.get(
        `/product-master/variants/${row.master_id}`,
      );
      setDetail(data.data);
    } catch (requestError) {
      setError(errorText(requestError, "Could not load offer details."));
    }
  };

  const updateReviewDraft = (key, value) => {
    setReviewDraft((draft) => ({ ...draft, [key]: value }));
  };

  const startReview = (review) => {
    setEditingReview(review.review_id);
    setReviewDraft(makeReviewDraft(review));
    setNotice("");
    setError("");
  };

  const sendForReview = (review) => {
    setEditingReview(null);
    setReviewDraft(null);
    setNotice(`Product #${review.review_id} remains in the review queue.`);
  };

  const resolveReview = async (review, masterId = null) => {
    setResolvingReview(review.review_id);
    setError("");
    setNotice("");
    try {
      const payload = {
        brand: reviewDraft.brand,
        barcode: reviewDraft.barcode,
        variant: {
          model: reviewDraft.model,
          size: reviewDraft.size,
          pack_count: reviewDraft.pack_count,
          color: reviewDraft.color,
        },
        ...(reviewDraft.product_category_id
          ? { product_category_id: Number(reviewDraft.product_category_id) }
          : {}),
        ...(masterId ? { master_id: Number(masterId) } : {}),
      };
      const { data } = await api.post(
        `/product-master/reviews/${review.review_id}/accept`,
        payload,
      );
      const result = data.data;
      if (result?.action === "review") {
        const incoming = review.source_payload || {};
        setReviews((items) =>
          items.map((item) =>
            item.review_id === review.review_id
              ? {
                  ...item,
                  source_payload: {
                    ...incoming,
                    brand: reviewDraft.brand,
                    barcode: reviewDraft.barcode,
                    product_category_id:
                      reviewDraft.product_category_id ||
                      incoming.product_category_id,
                    variant: {
                      ...(incoming.variant || {}),
                      model: reviewDraft.model,
                      size: reviewDraft.size,
                      pack_count: reviewDraft.pack_count,
                      color: reviewDraft.color,
                    },
                  },
                  reason: result.reason || item.reason,
                  candidates: result.candidates || item.candidates,
                }
              : item,
          ),
        );
        setNotice(
          `The server found a possible existing match for review #${review.review_id}. Compare the candidates below and link the correct product, or accept it as new if it is a distinct variant.`,
        );
        return;
      }
      setNotice(`Review resolved to Product Master #${result.master_id}.`);
      setEditingReview(null);
      setReviewDraft(null);
      await Promise.all([loadReviews(), loadProducts()]);
    } catch (requestError) {
      setError(errorText(requestError, "Could not resolve this review."));
    } finally {
      setResolvingReview(null);
    }
  };

  return (
    <div className="min-h-screen bg-gray-50 px-4 py-8 text-gray-900">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <Typography variant="h4">Deduplicated Product Master</Typography>
          <Typography className="mt-1 text-gray-600">
            One row per product variant, with marketplace offers grouped under
            the representative product.
          </Typography>
        </div>
        <div className="flex gap-2">
          <Button
            size="sm"
            variant={tab === "products" ? "filled" : "outlined"}
            onClick={() => setTab("products")}
          >
            Products
          </Button>
          <Button
            size="sm"
            variant={tab === "review" ? "filled" : "outlined"}
            onClick={() => setTab("review")}
          >
            Incoming review ({reviews.length})
          </Button>
          <Button
            size="sm"
            variant={tab === "sync" ? "filled" : "outlined"}
            onClick={() => {
              setTab("sync");
              loadCatalogueSyncStatus();
            }}
          >
            CHA Catalogue Sync
          </Button>
        </div>
      </div>

      {error && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800" role="alert">
          {error}
        </div>
      )}
      {notice && (
        <div className="mb-4 rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900" role="status">
          {notice}
        </div>
      )}

      {stats && (
        <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
            <div className="text-xs text-gray-500">Total Master Products</div>
            <div className="mt-1 text-xl font-bold text-gray-900">
              {Number(stats.total_variants || 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
            <div className="text-xs text-gray-500">Deduplicated (Multi-Offer)</div>
            <div className="mt-1 text-xl font-bold text-blue-700">
              {Number(stats.deduplicated_variants || 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
            <div className="text-xs text-gray-500">Pending Reviews</div>
            <div className="mt-1 text-xl font-bold text-amber-700">
              {Number(stats.pending_reviews || 0).toLocaleString()}
            </div>
          </div>
          <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
            <div className="text-xs text-gray-500">CHA-Aligned Categories</div>
            <div className="mt-1 text-xl font-bold text-green-700">
              {Number(stats.aligned_categories || 0).toLocaleString()} /{" "}
              {Number(stats.total_categories || 0).toLocaleString()}
            </div>
          </div>
        </div>
      )}

      {tab === "products" ? (
        <>
          <Card className="mb-4">
            <CardBody className="flex flex-wrap items-end gap-3 p-4">
              <div className="w-full md:w-72">
                <Input
                  label="Search product, brand, or size"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                />
              </div>
              <label className="flex flex-col gap-1 text-xs text-gray-600">
                Marketplace
                <select
                  aria-label="Marketplace"
                  className="min-w-40 rounded border border-gray-300 bg-white px-3 py-2 text-sm"
                  value={platform}
                  onChange={(event) => setPlatform(event.target.value)}
                >
                  <option value="">All marketplaces</option>
                  {marketplaces.map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex min-w-64 flex-col gap-1 text-xs text-gray-600">
                HBD product category
                <select
                  aria-label="HBD product category"
                  className="rounded border border-gray-300 bg-white px-3 py-2 text-sm"
                  value={category}
                  onChange={(event) => setCategory(event.target.value)}
                >
                  <option value="">All categories</option>
                  {categories.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.id} — {item.category_path || item.path || item.name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-2 rounded border border-gray-200 bg-gray-50 px-3 py-2 text-xs font-medium text-gray-700">
                <input
                  type="checkbox"
                  checked={multiOfferOnly}
                  onChange={(event) => setMultiOfferOnly(event.target.checked)}
                />
                Deduplicated (multi-offer) only
              </label>
              <span className="ml-auto text-sm text-gray-500">
                {total.toLocaleString()} products
              </span>
            </CardBody>
          </Card>

          <Card className="overflow-hidden">
            <CardBody className="overflow-x-auto p-0">
              {loading ? (
                <div className="flex justify-center p-12">
                  <Spinner />
                </div>
              ) : (
                <table className="w-full min-w-[1050px] text-left text-sm">
                  <thead className="bg-gray-100 text-xs uppercase text-gray-600">
                    <tr>
                      {[
                        "Sources",
                        "Representative product",
                        "Brand / variant",
                        "HBD & CHA category",
                        "Offers",
                        "Price",
                        "Representative reason",
                      ].map((name) => (
                        <th key={name} className="px-4 py-3">
                          {name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <React.Fragment key={row.master_id}>
                        <tr className="border-b hover:bg-gray-50">
                          <td className="px-4 py-3">
                            <button
                              type="button"
                              aria-expanded={expanded === row.master_id}
                              aria-label={`${expanded === row.master_id ? "Hide" : "Show"} offers for ${row.product_name}`}
                              className="rounded px-2 py-1 text-lg text-blue-700 hover:bg-blue-50"
                              onClick={() => toggleDetails(row)}
                            >
                              {expanded === row.master_id ? "−" : "+"}
                            </button>
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex items-center gap-3">
                              {row.representative_offer?.image_url && (
                                <img
                                  src={row.representative_offer.image_url}
                                  alt=""
                                  loading="lazy"
                                  className="h-12 w-12 rounded object-contain"
                                  onError={(event) => {
                                    event.currentTarget.style.display = "none";
                                  }}
                                />
                              )}
                              <div>
                                <div className="font-semibold">
                                  {field(
                                    row.representative_offer?.title ||
                                      row.product_name,
                                  )}
                                </div>
                                <div className="text-xs text-gray-500">
                                  Master #{row.master_id}
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="px-4 py-3">
                            {field(row.brand)}
                            <div className="text-xs text-gray-500">
                              {variantSummary(row)}
                            </div>
                          </td>
                          <td className="px-4 py-3">
                            <div>
                              {field(
                                row.category_path ||
                                  categoryPath.get(row.product_category_id) ||
                                  (row.product_category_id
                                    ? `Category #${row.product_category_id}`
                                    : "Unassigned"),
                              )}
                            </div>
                            {row.product_category_id && (
                              <div className="mt-1 text-xs">
                                {row.cha_alignment_status === "matched" &&
                                row.cha_product_category_id ? (
                                  <span className="inline-block rounded bg-green-50 px-1.5 py-0.5 text-green-700">
                                    CHA #{row.cha_product_category_id}
                                  </span>
                                ) : (
                                  <span className="inline-block rounded bg-amber-50 px-1.5 py-0.5 text-amber-700">
                                    CHA {row.cha_alignment_status || "unmapped"}
                                  </span>
                                )}
                              </div>
                            )}
                          </td>
                          <td className="px-4 py-3">{row.offer_count}</td>
                          <td className="px-4 py-3 font-medium">
                            <div>{money(row.representative_offer?.price)}</div>
                            {row.representative_offer?.list_price != null &&
                              row.representative_offer?.price != null &&
                              row.representative_offer.list_price >
                                row.representative_offer.price && (
                                <div className="text-xs text-gray-400 line-through">
                                  {money(row.representative_offer.list_price)}
                                </div>
                              )}
                            <div className="text-xs font-normal text-gray-500">
                              via {field(row.representative_offer?.platform)}
                            </div>
                          </td>
                          <td className="max-w-xs px-4 py-3 text-xs text-gray-600">
                            {field(row.representative_reason)}
                          </td>
                        </tr>
                        {expanded === row.master_id && (
                          <tr className="border-b bg-blue-gray-50">
                            <td colSpan={7} className="p-4">
                              {!detail ||
                              detail.master_id !== row.master_id ? (
                                <Spinner className="mx-auto" />
                              ) : (
                                <div className="overflow-x-auto">
                                  <table className="w-full min-w-[850px] text-left text-sm">
                                    <thead>
                                      <tr className="text-xs uppercase text-gray-500">
                                        {[
                                          "Marketplace",
                                          "Source ID",
                                          "Availability",
                                          "Product URL",
                                          "Last seen",
                                        ].map((heading) => (
                                          <th
                                            key={heading}
                                            className="px-3 py-2"
                                          >
                                            {heading}
                                          </th>
                                        ))}
                                      </tr>
                                    </thead>
                                    <tbody>
                                      {(detail.offers || []).map((offer) => (
                                        <tr
                                          key={offer.offer_id}
                                          className="border-t"
                                        >
                                          <td className="px-3 py-2">
                                            {offer.platform}
                                          </td>
                                          <td className="px-3 py-2 text-xs text-gray-500">
                                            {field(offer.source_id)}
                                          </td>
                                          <td className="px-3 py-2">
                                            {field(offer.availability)}
                                          </td>
                                          <td className="px-3 py-2">
                                            {offer.source_url ? (
                                              <a
                                                className="text-blue-600 underline"
                                                href={offer.source_url}
                                                target="_blank"
                                                rel="noreferrer"
                                              >
                                                Open offer
                                              </a>
                                            ) : (
                                              "—"
                                            )}
                                          </td>
                                          <td className="px-3 py-2">
                                            {field(offer.last_seen_at)}
                                          </td>
                                        </tr>
                                      ))}
                                    </tbody>
                                  </table>
                                </div>
                              )}
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    ))}
                    {!rows.length && (
                      <tr>
                        <td
                          colSpan={7}
                          className="p-10 text-center text-gray-500"
                        >
                          No canonical products yet. Load the local sample to
                          populate this list.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              )}
            </CardBody>
            <div className="flex items-center justify-end gap-3 border-t p-3 text-sm">
              <Button
                size="sm"
                variant="outlined"
                disabled={page <= 1}
                onClick={() => setPage((value) => value - 1)}
              >
                Previous
              </Button>
              <span>
                Page {page} of {pages}
              </span>
              <Button
                size="sm"
                variant="outlined"
                disabled={page >= pages}
                onClick={() => setPage((value) => value + 1)}
              >
                Next
              </Button>
            </div>
          </Card>
        </>
      ) : tab === "review" ? (
        <Card>
          <CardBody className="overflow-x-auto p-0">
            <table className="w-full min-w-[1000px] text-left text-sm">
              <thead className="bg-gray-100 text-xs uppercase text-gray-600">
                <tr>
                  {[
                    "Incoming product",
                    "Marketplace",
                    "Evidence / issue",
                    "Candidates",
                    "Actions",
                  ].map((heading) => (
                    <th key={heading} className="px-4 py-3">
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {reviews.map((review) => {
                  const incoming = review.source_payload || {};
                  const incomingVariant = {
                    ...(incoming.variant || {}),
                    ...incoming,
                  };
                  const isEditing = editingReview === review.review_id;
                  const isResolving = resolvingReview === review.review_id;
                  return (
                    <tr
                      key={review.review_id}
                      className="border-b align-top"
                    >
                      <td className="px-4 py-4">
                        <div className="font-semibold">
                          {incoming.product_name || "Untitled product"}
                        </div>
                        <div className="text-xs text-gray-500">
                          {incoming.brand || "Brand not provided"}
                        </div>
                        <div className="mt-1 text-xs">
                          {variantSummary(incomingVariant)}
                        </div>
                      </td>
                      <td className="px-4 py-4">
                        {review.platform}
                        <div className="text-xs text-gray-500">
                          Source: {review.source_id}
                        </div>
                      </td>
                      <td className="max-w-xs px-4 py-4 text-xs">
                        {review.reason}
                      </td>
                      <td className="px-4 py-4">
                        {review.candidates?.length ? (
                          <div className="space-y-2">
                            {review.candidates.map((candidate) => {
                              const differences = [
                                ["Brand", incoming.brand, candidate.brand],
                                [
                                  "Model",
                                  incomingVariant.model,
                                  candidate.model,
                                ],
                                [
                                  "Size",
                                  incomingVariant.size,
                                  candidate.size,
                                ],
                                [
                                  "Pack",
                                  incomingVariant.pack_count,
                                  candidate.pack_count,
                                ],
                                [
                                  "Color",
                                  incomingVariant.color,
                                  candidate.color,
                                ],
                                [
                                  "Barcode",
                                  incoming.barcode,
                                  candidate.barcode,
                                ],
                              ].filter(
                                ([, incomingValue, candidateValue]) =>
                                  incomingValue || candidateValue,
                              );
                              return (
                                <div
                                  key={candidate.master_id}
                                  className="rounded border border-gray-200 bg-gray-50 p-3"
                                >
                                  <div className="font-medium">
                                    #{candidate.master_id}{" "}
                                    {candidate.product_name}
                                  </div>
                                  <div className="mt-1 space-y-1 text-xs text-gray-600">
                                    {differences.map(
                                      ([label, incomingValue, candidateValue]) => (
                                        <div key={label}>
                                          {label}: incoming{" "}
                                          <strong>{field(incomingValue)}</strong>
                                          {" · "}candidate{" "}
                                          <strong>{field(candidateValue)}</strong>
                                        </div>
                                      ),
                                    )}
                                  </div>
                                  {isEditing && (
                                    <Button
                                      size="sm"
                                      className="mt-2"
                                      disabled={isResolving}
                                      onClick={() =>
                                        resolveReview(review, candidate.master_id)
                                      }
                                    >
                                      Link to #{candidate.master_id}
                                    </Button>
                                  )}
                                </div>
                              );
                            })}
                          </div>
                        ) : (
                          <span className="text-gray-500">
                            No matching candidates found.
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-4">
                        {isEditing ? (
                          <div className="min-w-64 space-y-3">
                            <Input
                              label="Brand"
                              aria-label="Brand"
                              value={reviewDraft.brand}
                              onChange={(event) =>
                                updateReviewDraft("brand", event.target.value)
                              }
                            />
                            <Input
                              label="Model"
                              aria-label="Model"
                              value={reviewDraft.model}
                              onChange={(event) =>
                                updateReviewDraft("model", event.target.value)
                              }
                            />
                            <Input
                              label="Size / quantity"
                              aria-label="Size / quantity"
                              value={reviewDraft.size}
                              onChange={(event) =>
                                updateReviewDraft("size", event.target.value)
                              }
                            />
                            <Input
                              label="Pack count"
                              aria-label="Pack count"
                              value={reviewDraft.pack_count}
                              onChange={(event) =>
                                updateReviewDraft(
                                  "pack_count",
                                  event.target.value,
                                )
                              }
                            />
                            <Input
                              label="Color"
                              aria-label="Color"
                              value={reviewDraft.color}
                              onChange={(event) =>
                                updateReviewDraft("color", event.target.value)
                              }
                            />
                            <Input
                              label="Barcode"
                              aria-label="Barcode"
                              value={reviewDraft.barcode}
                              onChange={(event) =>
                                updateReviewDraft("barcode", event.target.value)
                              }
                            />
                            <label className="flex flex-col gap-1 text-xs text-gray-600">
                              HBD product category
                              <select
                                aria-label={`HBD category for review ${review.review_id}`}
                                className="w-full rounded border border-gray-300 bg-white px-3 py-2 text-sm"
                                value={reviewDraft.product_category_id}
                                onChange={(event) =>
                                  updateReviewDraft(
                                    "product_category_id",
                                    event.target.value,
                                  )
                                }
                              >
                                <option value="">Unassigned</option>
                                {categories.map((item) => (
                                  <option key={item.id} value={item.id}>
                                    {item.id} —{" "}
                                    {item.category_path ||
                                      item.path ||
                                      item.name}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <div className="flex flex-wrap gap-2">
                              <Button
                                size="sm"
                                disabled={isResolving}
                                onClick={() => resolveReview(review)}
                              >
                                Accept as new
                              </Button>
                              <Button
                                size="sm"
                                variant="outlined"
                                disabled={isResolving}
                                onClick={() => sendForReview(review)}
                              >
                                Send for review
                              </Button>
                              <Button
                                size="sm"
                                variant="text"
                                disabled={isResolving}
                                onClick={() => {
                                  setEditingReview(null);
                                  setReviewDraft(null);
                                }}
                              >
                                Cancel
                              </Button>
                            </div>
                          </div>
                        ) : (
                          <Button
                            size="sm"
                            onClick={() => startReview(review)}
                          >
                            Review & resolve
                          </Button>
                        )}
                      </td>
                    </tr>
                  );
                })}
                {!reviews.length && (
                  <tr>
                    <td
                      colSpan={5}
                      className="p-10 text-center text-gray-500"
                    >
                      No incoming products need review.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </CardBody>
        </Card>
      ) : (
        <div className="space-y-4">
          {syncStatus && (
            <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
              <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
                <div className="text-xs text-gray-500">Processed / Synced</div>
                <div className="mt-1 text-xl font-bold text-green-700">
                  {Number(syncStatus.synced_count || 0).toLocaleString()}
                </div>
              </div>
              <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
                <div className="text-xs text-gray-500">Pending Outbound</div>
                <div className="mt-1 text-xl font-bold text-amber-700">
                  {Number(syncStatus.pending_outbound || 0).toLocaleString()}
                </div>
              </div>
              <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
                <div className="text-xs text-gray-500">Locked (CHA Manual Edits)</div>
                <div className="mt-1 text-xl font-bold text-blue-700">
                  {Number(syncStatus.locked_count || 0).toLocaleString()}
                </div>
              </div>
              <div className="rounded-lg border border-gray-200 bg-white p-3 shadow-sm">
                <div className="text-xs text-gray-500">CityHangaround Catalogue</div>
                <div className="mt-1 text-xl font-bold text-gray-900">
                  {Number(syncStatus.total_cha_catalogue || 0).toLocaleString()}
                </div>
              </div>
            </div>
          )}

          <Card>
            <CardBody className="flex flex-wrap items-end gap-3 p-4">
              <label className="flex flex-col gap-1 text-xs text-gray-600">
                Batch size
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={syncBatchLimit}
                  onChange={(e) => setSyncBatchLimit(Number(e.target.value) || 50)}
                  className="w-28 rounded border border-gray-300 bg-white px-3 py-2 text-sm"
                />
              </label>
              <label className="flex flex-col gap-1 text-xs text-gray-600">
                Offset
                <input
                  type="number"
                  min={0}
                  value={syncOffset}
                  onChange={(e) => setSyncOffset(Math.max(0, Number(e.target.value) || 0))}
                  className="w-32 rounded border border-gray-300 bg-white px-3 py-2 text-sm"
                />
              </label>
              <Button size="sm" variant="outlined" disabled={syncBusy} onClick={loadCatalogueSyncStatus}>
                Refresh Status
              </Button>
            </CardBody>
          </Card>

          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Card>
              <CardBody className="space-y-3 p-4">
                <Typography variant="h6">Outbound: Product Master → CityHangaround</Typography>
                <p className="text-xs text-gray-600">
                  Only products with aligned (matched) CHA categories are eligible. Existing catalogue rows are updated in place without duplicates.
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outlined" disabled={syncBusy} onClick={previewOutboundBatch}>
                    Preview Outbound Batch
                  </Button>
                  {outboundPreview && outboundPreview.ready_count > 0 && (
                    <Button size="sm" color="green" disabled={syncBusy} onClick={approveOutboundBatch}>
                      Approve & Sync Batch ({outboundPreview.ready_count})
                    </Button>
                  )}
                </div>
                {outboundPreview && (
                  <div className="rounded border border-gray-200 bg-gray-50 p-3 text-xs space-y-1">
                    <div>
                      Scanned: <strong>{outboundPreview.scanned}</strong> · Ready:{" "}
                      <strong className="text-green-700">{outboundPreview.ready_count}</strong> · Blocked:{" "}
                      <strong className="text-amber-700">{outboundPreview.blocked_count}</strong>
                    </div>
                    {outboundPreview.ready_sample?.length > 0 && (
                      <div className="pt-1">
                        <strong>Ready sample:</strong>
                        <ul className="list-disc pl-4">
                          {outboundPreview.ready_sample.slice(0, 5).map((r) => (
                            <li key={r.master_id}>
                              #{r.master_id} {r.title} → CHA Cat #{r.cha_product_category_id} ({money(r.offer_price)})
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {outboundPreview.blocked_sample?.length > 0 && (
                      <div className="pt-1 text-amber-800">
                        <strong>Blocked sample:</strong>{" "}
                        {outboundPreview.blocked_sample
                          .slice(0, 5)
                          .map((b) => `#${b.master_id} (${b.reason})`)
                          .join(", ")}
                      </div>
                    )}
                  </div>
                )}
              </CardBody>
            </Card>

            <Card>
              <CardBody className="space-y-3 p-4">
                <Typography variant="h6">Inbound: CityHangaround → Product Master</Typography>
                <p className="text-xs text-gray-600">
                  Captures new or modified offline, vendor, and admin products from product_catalogue, reverse-maps their categories, and locks manual CHA edits.
                </p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="outlined" disabled={syncBusy} onClick={previewInboundBatch}>
                    Preview Inbound Batch
                  </Button>
                  {inboundPreview &&
                    inboundPreview.new_count + inboundPreview.modified_count > 0 && (
                      <Button size="sm" color="blue" disabled={syncBusy} onClick={approveInboundBatch}>
                        Approve & Capture Batch ({inboundPreview.new_count + inboundPreview.modified_count})
                      </Button>
                    )}
                </div>
                {inboundPreview && (
                  <div className="rounded border border-gray-200 bg-gray-50 p-3 text-xs space-y-1">
                    <div>
                      Scanned: <strong>{inboundPreview.scanned}</strong> · New:{" "}
                      <strong className="text-blue-700">{inboundPreview.new_count}</strong> · Modified:{" "}
                      <strong className="text-amber-700">{inboundPreview.modified_count}</strong> · Unchanged:{" "}
                      <strong>{inboundPreview.unchanged_count}</strong>
                    </div>
                    {inboundPreview.new_sample?.length > 0 && (
                      <div className="pt-1">
                        <strong>New / Offline sample:</strong>
                        <ul className="list-disc pl-4">
                          {inboundPreview.new_sample.slice(0, 5).map((item) => (
                            <li key={item.catalogue_id}>
                              CHA #{item.catalogue_id} {item.name} ({item.source_kind}) → HBD Cat{" "}
                              {item.mapped_hbd_category_id ? `#${item.mapped_hbd_category_id}` : "Unaligned"}
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>
                )}
              </CardBody>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
