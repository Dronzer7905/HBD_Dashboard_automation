import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import api from "../../configs/api";

const DEFAULT_PAGE_SIZE = 50;

function getErrorMessage(error, fallback) {
  return (
    error?.response?.data?.message ||
    error?.response?.data?.error ||
    error?.message ||
    fallback
  );
}

function getContextData(item) {
  if (item?.live_context) {
    return {
      name: item.live_context.business_name || "—",
      detail: item.live_context.address || "",
      error: "",
    };
  }
  if (!item?.row_data) {
    return { name: "Context unavailable", detail: "", error: "" };
  }

  try {
    const parsed =
      typeof item.row_data === "string"
        ? JSON.parse(item.row_data)
        : item.row_data;
    return {
      name: parsed.business_name || parsed.product_name || "—",
      detail: parsed.address || parsed.brand || "",
      error: "",
    };
  } catch {
    return {
      name: "Context unavailable",
      detail: "",
      error: "The stored row context is not valid JSON.",
    };
  }
}

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "Unknown date" : date.toLocaleString();
}

function StatusMessage({ message, onDismiss }) {
  if (!message) return null;
  const isError = message.type === "error";
  return (
    <div
      role={isError ? "alert" : "status"}
      aria-live="polite"
      className={`mb-5 flex items-start justify-between gap-4 rounded-lg border px-4 py-3 text-sm ${
        isError
          ? "border-red-200 bg-red-50 text-red-800"
          : "border-green-200 bg-green-50 text-green-800"
      }`}
    >
      <p>{message.text}</p>
      <button
        type="button"
        onClick={onDismiss}
        className="shrink-0 font-semibold underline"
        aria-label="Dismiss message"
      >
        Dismiss
      </button>
    </div>
  );
}

export function UnmatchedDataReview() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [counts, setCounts] = useState({});
  const [selectedType, setSelectedType] = useState(
    searchParams.get("type") || "city",
  );
  const [listData, setListData] = useState([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE);
  const [total, setTotal] = useState(0);
  const [totalPages, setTotalPages] = useState(1);
  const [searchInput, setSearchInput] = useState("");
  const [searchTerm, setSearchTerm] = useState("");
  const [selectedIds, setSelectedIds] = useState([]);
  const [proposedValues, setProposedValues] = useState({});
  const [loadingCounts, setLoadingCounts] = useState(true);
  const [loadingList, setLoadingList] = useState(false);
  const [savingId, setSavingId] = useState(null);
  const [bulkSaving, setBulkSaving] = useState(false);
  const [countsError, setCountsError] = useState("");
  const [pageError, setPageError] = useState("");
  const [message, setMessage] = useState(null);

  const fetchCounts = useCallback(async () => {
    setLoadingCounts(true);
    setCountsError("");
    try {
      const response = await api.get("/unmatched/counts");
      if (
        response.data?.status !== "success" ||
        !response.data.data ||
        typeof response.data.data !== "object"
      ) {
        throw new Error(
          response.data?.message || "The unmatched count response was invalid.",
        );
      }

      const nextCounts = response.data.data;
      setCounts(nextCounts);
      if (!searchParams.get("type")) {
        const firstPendingType = Object.keys(nextCounts).find(
          (type) => Number(nextCounts[type]) > 0,
        );
        if (firstPendingType && Number(nextCounts[selectedType]) === 0) {
          setSelectedType(firstPendingType);
          setSearchParams({ type: firstPendingType });
          setPage(1);
        }
      }
    } catch (error) {
      setCountsError(
        getErrorMessage(error, "Unable to load unmatched review counts."),
      );
    } finally {
      setLoadingCounts(false);
    }
  }, [searchParams, selectedType, setSearchParams]);

  const fetchList = useCallback(async (dataType, requestedPage, limit) => {
    setLoadingList(true);
    setPageError("");
    try {
      const response = await api.get("/unmatched/list", {
        params: {
          data_type: dataType,
          page: requestedPage,
          limit,
        },
      });
      if (
        response.data?.status !== "success" ||
        !Array.isArray(response.data.data)
      ) {
        throw new Error(
          response.data?.message || "The unmatched review list was invalid.",
        );
      }

      const pages = Math.max(1, Number(response.data.total_pages) || 1);
      setTotal(Number(response.data.total) || 0);
      setTotalPages(pages);
      if (requestedPage > pages) {
        setPage(pages);
        return;
      }
      setListData(response.data.data);
      setSelectedIds([]);
      setProposedValues({});
    } catch (error) {
      setListData([]);
      setPageError(
        getErrorMessage(error, "Unable to load unmatched review records."),
      );
    } finally {
      setLoadingList(false);
    }
  }, []);

  useEffect(() => {
    fetchCounts();
  }, [fetchCounts]);

  useEffect(() => {
    const urlType = searchParams.get("type");
    if (urlType && urlType !== selectedType) {
      setSelectedType(urlType);
      setPage(1);
    }
  }, [searchParams, selectedType]);

  useEffect(() => {
    if (selectedType) {
      fetchList(selectedType, page, pageSize);
    } else {
      setListData([]);
      setTotal(0);
    }
  }, [fetchList, page, pageSize, selectedType]);

  const visibleRows = useMemo(() => {
    const query = searchTerm.trim().toLowerCase();
    if (!query) return listData;
    return listData.filter((item) => {
      const context = getContextData(item);
      return [
        item.review_id,
        item.data_type,
        item.invalid_value,
        context.name,
        context.detail,
        item.table_name,
        item.correction_status,
      ]
        .filter((value) => value !== null && value !== undefined)
        .some((value) => String(value).toLowerCase().includes(query));
    });
  }, [listData, searchTerm]);

  const pageIds = listData.map((item) => item.review_id);
  const allPageSelected =
    pageIds.length > 0 && pageIds.every((id) => selectedIds.includes(id));
  const selectedRows = listData.filter((item) =>
    selectedIds.includes(item.review_id),
  );

  const selectType = (type) => {
    setSelectedType(type);
    setSearchParams({ type });
    setPage(1);
    setSearchInput("");
    setSearchTerm("");
    setSelectedIds([]);
    setProposedValues({});
    setMessage(null);
  };

  const changePageSize = (event) => {
    setPageSize(Number(event.target.value));
    setPage(1);
    setSelectedIds([]);
  };

  const setProposedValue = (id, value) => {
    setProposedValues((current) => ({ ...current, [id]: value }));
  };

  const removeResolvedRows = (resolvedIds) => {
    const resolved = new Set(resolvedIds);
    setListData((current) =>
      current.filter((item) => !resolved.has(item.review_id)),
    );
    setTotal((current) => Math.max(0, current - resolvedIds.length));
    setCounts((current) => ({
      ...current,
      [selectedType]: Math.max(
        0,
        Number(current[selectedType] || 0) - resolvedIds.length,
      ),
    }));
    setSelectedIds((current) =>
      current.filter((id) => !resolved.has(id)),
    );
    setProposedValues((current) => {
      const next = { ...current };
      resolvedIds.forEach((id) => delete next[id]);
      return next;
    });

    if (listData.length === resolvedIds.length && page > 1) {
      setPage((current) => current - 1);
    }
  };

  const applyCorrections = async (rows, isBulk = false) => {
    if (!rows.length) {
      setMessage({ type: "error", text: "Select at least one review row." });
      return;
    }

    const missingValues = rows.filter(
      (item) => !proposedValues[item.review_id]?.trim(),
    );
    if (missingValues.length) {
      setMessage({
        type: "error",
        text: `Enter a corrected value for each selected row. Missing values for review ID(s): ${missingValues
          .map((item) => item.review_id)
          .join(", ")}.`,
      });
      return;
    }

    setMessage(null);
    if (isBulk) setBulkSaving(true);
    else setSavingId(rows[0].review_id);

    const resolvedIds = [];
    const failures = [];
    for (const item of rows) {
      try {
        const response = await api.post("/unmatched/fix", {
          id: item.review_id,
          data_type: selectedType,
          new_value: proposedValues[item.review_id].trim(),
        });
        if (response.data?.status !== "success") {
          throw new Error(
            response.data?.message || "The correction was not accepted.",
          );
        }
        resolvedIds.push(item.review_id);
      } catch (error) {
        failures.push({
          id: item.review_id,
          reason: getErrorMessage(error, "Correction failed."),
        });
      }
    }

    if (resolvedIds.length) removeResolvedRows(resolvedIds);
    if (failures.length) {
      const firstFailure = failures[0];
      setMessage({
        type: "error",
        text: `${resolvedIds.length} correction(s) applied; ${failures.length} failed. Review ID ${firstFailure.id}: ${firstFailure.reason}`,
      });
    } else {
      setMessage({
        type: "success",
        text: `${resolvedIds.length} correction(s) applied successfully.`,
      });
    }

    setSavingId(null);
    setBulkSaving(false);
  };

  const addLocationToMaster = async (item) => {
    if (
      !window.confirm(
        "Add this location to the Location Master and re-integrate the record?",
      )
    ) {
      return;
    }

    setSavingId(item.review_id);
    setMessage(null);
    try {
      const response = await api.post("/unmatched/add-to-location-master", {
        id: item.review_id,
      });
      if (response.data?.status !== "success") {
        throw new Error(
          response.data?.message || "The location could not be added.",
        );
      }
      removeResolvedRows([item.review_id]);
      setMessage({
        type: "success",
        text: `Review ID ${item.review_id} was added to the Location Master.`,
      });
    } catch (error) {
      setMessage({
        type: "error",
        text: getErrorMessage(error, "Unable to add this location."),
      });
    } finally {
      setSavingId(null);
    }
  };

  return (
    <main className="min-h-screen bg-blue-gray-50/50 p-4 md:p-6">
      <header className="mb-6">
        <p className="text-xs font-bold uppercase tracking-[0.2em] text-blue-600">
          Category &amp; Catalog Mapping
        </p>
        <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-3xl font-bold tracking-tight text-blue-gray-900">
              Unmatched Data Review
            </h1>
            <p className="mt-2 max-w-3xl text-sm text-blue-gray-600">
              Search pending category and location records, review their
              context, and apply corrections individually or in a batch.
            </p>
          </div>
          <span className="rounded-full bg-blue-100 px-3 py-1 text-xs font-bold text-blue-800">
            AR-1.9
          </span>
        </div>
      </header>

      <StatusMessage message={message} onDismiss={() => setMessage(null)} />

      {countsError && (
        <div
          role="alert"
          className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
        >
          <span>{countsError}</span>
          <button
            type="button"
            onClick={fetchCounts}
            className="font-semibold underline"
          >
            Retry counts
          </button>
        </div>
      )}

      {pageError && (
        <div
          role="alert"
          className="mb-5 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800"
        >
          <span>{pageError}</span>
          <button
            type="button"
            onClick={() =>
              selectedType && fetchList(selectedType, page, pageSize)
            }
            className="font-semibold underline"
          >
            Retry list
          </button>
        </div>
      )}

      <section
        aria-label="Pending unmatched counts"
        className="mb-5 grid grid-cols-2 gap-3 lg:grid-cols-4"
      >
        {Object.entries(counts).map(([type, count]) => (
          <button
            key={type}
            type="button"
            onClick={() => selectType(type)}
            aria-pressed={selectedType === type}
            className={`rounded-xl border bg-white p-4 text-left shadow-sm transition hover:-translate-y-0.5 hover:shadow ${
              selectedType === type
                ? "border-blue-500 ring-2 ring-blue-100"
                : "border-blue-gray-100"
            }`}
          >
            <span className="block text-xs font-bold uppercase tracking-wide text-blue-gray-500">
              {type.replaceAll("_", " ")}
            </span>
            <span
              className={`mt-2 block text-2xl font-bold ${
                Number(count) > 0 ? "text-amber-700" : "text-green-700"
              }`}
            >
              {loadingCounts ? "…" : Number(count).toLocaleString()}
            </span>
            <span className="mt-1 block text-xs text-blue-gray-500">
              pending reviews
            </span>
          </button>
        ))}
      </section>

      <section className="overflow-hidden rounded-xl border border-blue-gray-100 bg-white shadow-sm">
        <div className="flex flex-col gap-4 border-b border-blue-gray-100 p-4 lg:flex-row lg:items-end lg:justify-between">
          <div>
            <h2 className="text-lg font-semibold capitalize text-blue-gray-900">
              {selectedType.replaceAll("_", " ")} review queue
            </h2>
            <p className="mt-1 text-sm text-blue-gray-500">
              {total.toLocaleString()} pending record(s)
              {searchTerm ? ` · ${visibleRows.length} match(es) on this page` : ""}
            </p>
          </div>
          <div className="flex flex-col gap-2 sm:flex-row">
            <form
              className="flex gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                setSearchTerm(searchInput.trim());
              }}
            >
              <label className="sr-only" htmlFor="unmatched-search">
                Search current page
              </label>
              <input
                id="unmatched-search"
                type="search"
                value={searchInput}
                onChange={(event) => setSearchInput(event.target.value)}
                placeholder="Search current page"
                maxLength={255}
                className="min-w-0 rounded-md border border-blue-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100 sm:w-64"
              />
              <button
                type="submit"
                className="rounded-md bg-blue-600 px-3 py-2 text-sm font-semibold text-white hover:bg-blue-700"
              >
                Search
              </button>
            </form>
            <label className="flex items-center gap-2 text-sm text-blue-gray-600">
              Rows
              <select
                value={pageSize}
                onChange={changePageSize}
                className="rounded-md border border-blue-gray-200 bg-white px-2 py-2"
                aria-label="Rows per page"
              >
                {[25, 50, 100].map((size) => (
                  <option key={size} value={size}>
                    {size}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <p className="text-xs text-blue-gray-500 lg:text-right">
            Search filters the current page; use pagination to search other pages.
          </p>
        </div>

        <div className="flex flex-col gap-3 border-b border-blue-gray-100 bg-blue-gray-50/60 p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex flex-wrap items-center gap-3">
            <label className="flex items-center gap-2 text-sm font-medium text-blue-gray-700">
              <input
                type="checkbox"
                checked={allPageSelected}
                disabled={!listData.length || bulkSaving}
                onChange={() =>
                  setSelectedIds((current) =>
                    allPageSelected
                      ? current.filter((id) => !pageIds.includes(id))
                      : [...new Set([...current, ...pageIds])],
                  )
                }
                className="h-4 w-4 rounded border-blue-gray-300 text-blue-600 focus:ring-blue-500"
                aria-label="Select all rows on this page"
              />
              Select page
            </label>
            <span className="text-sm text-blue-gray-500">
              {selectedIds.length} selected
            </span>
          </div>
          <button
            type="button"
            disabled={!selectedIds.length || bulkSaving || Boolean(savingId)}
            onClick={() => applyCorrections(selectedRows, true)}
            className="rounded-md bg-green-700 px-4 py-2 text-sm font-semibold text-white hover:bg-green-800 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {bulkSaving
              ? "Applying corrections…"
              : `Approve ${selectedIds.length || ""} selected correction${selectedIds.length === 1 ? "" : "s"}`}
          </button>
        </div>
        <p className="border-b border-blue-gray-100 px-4 py-2 text-xs text-blue-gray-500">
          Enter a corrected value for every selected row before approving.
          Selected corrections are sent one at a time; partial success is reported.
        </p>

        {loadingList ? (
          <div
            className="flex min-h-48 items-center justify-center text-sm text-blue-gray-500"
            role="status"
          >
            Loading review records…
          </div>
        ) : visibleRows.length === 0 ? (
          <div className="p-10 text-center">
            <p className="font-semibold text-blue-gray-800">
              {searchTerm ? "No records match this search." : "All caught up."}
            </p>
            <p className="mt-1 text-sm text-blue-gray-500">
              {searchTerm
                ? "Try another term or search a different page."
                : "There are no pending records in this queue."}
            </p>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[1050px] border-collapse text-left">
              <thead className="bg-white">
                <tr>
                  {[
                    "Select",
                    "Review ID",
                    "Issue",
                    "Business / product",
                    "Detected value",
                    "Corrected value",
                    "Created",
                    "Quick resolve",
                  ].map((heading) => (
                    <th
                      key={heading}
                      scope="col"
                      className="border-b border-blue-gray-100 px-4 py-3 text-[11px] font-bold uppercase tracking-wide text-blue-gray-500"
                    >
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {visibleRows.map((item) => {
                  const context = getContextData(item);
                  const invalidValue = item.invalid_value || "";
                  const isMissing =
                    !invalidValue || /^missing_/i.test(invalidValue.trim());
                  const isSelected = selectedIds.includes(item.review_id);
                  const isSaving = savingId === item.review_id;

                  return (
                    <tr
                      key={item.review_id}
                      className="align-top transition hover:bg-blue-gray-50/60"
                    >
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <input
                          type="checkbox"
                          checked={isSelected}
                          disabled={bulkSaving || Boolean(savingId)}
                          onChange={(event) =>
                            setSelectedIds((current) =>
                              event.target.checked
                                ? [...new Set([...current, item.review_id])]
                                : current.filter((id) => id !== item.review_id),
                            )
                          }
                          aria-label={`Select review ${item.review_id}`}
                          className="h-4 w-4 rounded border-blue-gray-300 text-blue-600 focus:ring-blue-500"
                        />
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <span className="font-mono text-xs font-semibold text-blue-gray-700">
                          #{item.review_id}
                        </span>
                        <span className="mt-1 block text-xs capitalize text-blue-gray-400">
                          {item.data_type}
                        </span>
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <span
                          className={`inline-flex rounded-full px-2.5 py-1 text-[11px] font-bold ${
                            isMissing
                              ? "bg-red-100 text-red-800"
                              : "bg-amber-100 text-amber-800"
                          }`}
                        >
                          {isMissing ? "Missing value" : "Unmatched value"}
                        </span>
                        {context.error && (
                          <span
                            className="mt-2 block text-xs font-semibold text-red-700"
                            title={context.error}
                          >
                            Invalid context
                          </span>
                        )}
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <span className="block max-w-[220px] truncate text-sm font-semibold text-blue-gray-800">
                          {context.name}
                        </span>
                        <span className="mt-1 block max-w-[220px] truncate text-xs text-blue-gray-500">
                          {context.detail || item.table_name || "—"}
                        </span>
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <span
                          className={`inline-block max-w-[180px] break-words rounded px-2 py-1 text-sm ${
                            isMissing
                              ? "bg-red-50 text-red-700"
                              : "bg-amber-50 text-amber-800"
                          }`}
                        >
                          {invalidValue || "Empty"}
                        </span>
                        <span className="mt-1 block text-xs capitalize text-blue-gray-400">
                          {item.correction_status || "pending"}
                        </span>
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <label className="sr-only" htmlFor={`fix-${item.review_id}`}>
                          Corrected value for review {item.review_id}
                        </label>
                        <input
                          id={`fix-${item.review_id}`}
                          value={proposedValues[item.review_id] || ""}
                          onChange={(event) =>
                            setProposedValue(item.review_id, event.target.value)
                          }
                          disabled={bulkSaving || Boolean(savingId)}
                          maxLength={255}
                          placeholder={
                            item.data_type === "category"
                              ? "Canonical category"
                              : "Enter corrected value"
                          }
                          className="w-48 rounded-md border border-blue-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100 disabled:bg-blue-gray-50"
                        />
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4 text-xs text-blue-gray-500">
                        {formatDate(item.created_at)}
                      </td>
                      <td className="border-b border-blue-gray-50 px-4 py-4">
                        <div className="flex flex-col items-start gap-2">
                          <button
                            type="button"
                            disabled={
                              !proposedValues[item.review_id]?.trim() ||
                              bulkSaving ||
                              Boolean(savingId)
                            }
                            onClick={() => applyCorrections([item])}
                            className="rounded-md bg-blue-600 px-3 py-2 text-xs font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {isSaving ? "Applying…" : "Quick resolve"}
                          </button>
                          {selectedType !== "category" && (
                            <button
                              type="button"
                              disabled={bulkSaving || Boolean(savingId)}
                              onClick={() => addLocationToMaster(item)}
                              className="text-xs font-semibold text-green-700 underline hover:text-green-900 disabled:cursor-not-allowed disabled:opacity-50"
                            >
                              Add to Location Master
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <footer className="flex flex-col gap-3 border-t border-blue-gray-100 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-sm text-blue-gray-500">
            Page {page} of {totalPages} · {total.toLocaleString()} total
          </p>
          <div className="flex gap-2">
            <button
              type="button"
              disabled={page <= 1 || loadingList}
              onClick={() => setPage((current) => Math.max(1, current - 1))}
              className="rounded-md border border-blue-gray-200 px-3 py-2 text-sm font-semibold text-blue-gray-700 hover:bg-blue-gray-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Previous
            </button>
            <button
              type="button"
              disabled={page >= totalPages || loadingList}
              onClick={() =>
                setPage((current) => Math.min(totalPages, current + 1))
              }
              className="rounded-md border border-blue-gray-200 px-3 py-2 text-sm font-semibold text-blue-gray-700 hover:bg-blue-gray-50 disabled:cursor-not-allowed disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </footer>
      </section>
    </main>
  );
}

export default UnmatchedDataReview;
