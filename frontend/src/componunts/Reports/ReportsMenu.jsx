import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Spinner, Typography } from "@material-tailwind/react";
import api from "../../utils/Api";

const reportDefinitions = [
  {
    label: "Cities",
    aggregateKey: "cities",
    completedPath: "/dashboard/cities-report",
    pendingPath: "/dashboard/cities-pending-report",
  },
  {
    label: "Categories",
    aggregateKey: "categories",
    completedPath: "/dashboard/categories-report",
    pendingPath: "/dashboard/categories-pending-report",
  },
  {
    label: "Business Category",
    detailKey: "business_category",
    completedPath: "/dashboard/hbd-reports/detail?list=business_category&status=has_data",
    pendingPath: "/dashboard/hbd-reports/detail?list=business_category&status=pending",
  },
  {
    label: "Product Category",
    detailKey: "product_category",
    completedPath: "/dashboard/hbd-reports/detail?list=product_category&status=has_data",
    pendingPath: "/dashboard/hbd-reports/detail?list=product_category&status=pending",
  },
];

export default function ReportsMenu() {
  const [data, setData] = useState({ aggregate: null, business_category: null, product_category: null });
  const [loading, setLoading] = useState(true);
  const [hasError, setHasError] = useState(false);

  useEffect(() => {
    Promise.allSettled([
      api.get("/report/aggregate"),
      api.get("/hbd-reports/detail/business_category"),
      api.get("/hbd-reports/detail/product_category"),
    ]).then(([aggregateResult, businessResult, productResult]) => {
      const aggregate = aggregateResult.status === "fulfilled" ? aggregateResult.value.data : null;
      const getDetailSummary = (result) => {
        if (result.status !== "fulfilled") return null;
        const detail = result.value.data?.data;
        const summary = detail?.summary;
        if (!summary || detail.meta?.available === false) return null;
        return {
          completed: Number(summary.has_data) || 0,
          pending: Number(summary.pending) || 0,
          total: Number(summary.total) || 0,
        };
      };

      setData({
        aggregate,
        business_category: getDetailSummary(businessResult),
        product_category: getDetailSummary(productResult),
      });
      setHasError([aggregateResult, businessResult, productResult].some((result) => result.status === "rejected"));
    }).finally(() => setLoading(false));
  }, []);

  const summaries = useMemo(
    () => reportDefinitions.map((report) => {
      if (report.aggregateKey) {
        const rows = data.aggregate?.[report.aggregateKey];
        if (!Array.isArray(rows)) return { ...report, completed: null, pending: null, total: null };

        const totals = rows.reduce((summary, row) => ({
          completed: summary.completed + (Number(row.match_count) || 0),
          total: summary.total + (Number(row.total_count) || 0),
        }), { completed: 0, total: 0 });

        return {
          ...report,
          ...totals,
          pending: Math.max(totals.total - totals.completed, 0),
        };
      }

      return { ...report, ...(data[report.detailKey] || { completed: null, pending: null, total: null }) };
    }),
    [data],
  );

  const countLink = (count, path, label, className) => count === null ? (
    <span className="text-gray-400">—</span>
  ) : (
    <Link to={path} aria-label={`View ${label}`} className={className}>
      {count.toLocaleString()}
    </Link>
  );

  return (
    <main className="mx-auto mb-12 mt-8 max-w-6xl px-4">
      <header className="mb-6">
        <Typography variant="h4" color="blue-gray" className="font-bold">
          Reports Menu
        </Typography>
        <Typography variant="small" className="mt-1 text-gray-500">
          Completed and pending listing data by report.
        </Typography>
      </header>

      {loading ? (
        <div className="flex items-center justify-center gap-3 py-16">
          <Spinner className="h-8 w-8" />
          <Typography className="text-gray-600">Loading report totals...</Typography>
        </div>
      ) : (
        <>
          {hasError && (
            <p className="mb-3 text-sm text-amber-800" role="status">
              Some report totals could not be loaded.
            </p>
          )}
          <div className="overflow-x-auto border border-gray-200 bg-white shadow-sm">
          <table className="w-full min-w-[720px] border-collapse text-left">
            <thead className="border-b border-gray-200 bg-gray-50">
              <tr>
                <th className="px-5 py-3 text-xs font-semibold uppercase text-gray-500">Report</th>
                <th className="px-5 py-3 text-right text-xs font-semibold uppercase text-gray-500">Completed</th>
                <th className="px-5 py-3 text-right text-xs font-semibold uppercase text-gray-500">Pending</th>
                <th className="px-5 py-3 text-right text-xs font-semibold uppercase text-gray-500">Total</th>
              </tr>
            </thead>
            <tbody>
              {summaries.map((report) => (
                <tr key={report.aggregateKey || report.detailKey} className="border-b border-gray-100 last:border-0 hover:bg-gray-50">
                  <th scope="row" className="px-5 py-4 font-medium text-gray-900">
                    {report.label}
                  </th>
                  <td className="px-5 py-4 text-right">
                    {countLink(report.completed, report.completedPath, `${report.label} completed report`, "font-semibold text-emerald-700 underline decoration-emerald-300 underline-offset-4 hover:text-emerald-900")}
                  </td>
                  <td className="px-5 py-4 text-right">
                    {countLink(report.pending, report.pendingPath, `${report.label} pending report`, "font-semibold text-amber-700 underline decoration-amber-300 underline-offset-4 hover:text-amber-900")}
                  </td>
                  <td className="px-5 py-4 text-right font-medium text-gray-700">
                    {report.total === null ? <span className="text-gray-400">—</span> : report.total.toLocaleString()}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </>
      )}
    </main>
  );
}