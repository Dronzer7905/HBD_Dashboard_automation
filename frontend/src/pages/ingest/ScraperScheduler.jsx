import { useCallback, useEffect, useRef, useState } from "react";
import api from "../../configs/api";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const LABELS = {
  search_term: "Search term", pages: "Pages", max_pages: "Maximum pages",
  category: "Category", categories: "Categories (comma separated)",
  subcategories: "Subcategories (comma separated)", selected_categories: "Categories (comma separated)",
  pincode: "Delivery pincode", pincodes: "Delivery pincode", mode: "Collection mode",
  max_categories: "Maximum categories", resume: "Use saved progress where supported",
};
const message = (error) => error.response?.data?.message || "The scraper service could not be reached.";
const date = (value) => value ? new Intl.DateTimeFormat("en-IN", {
  dateStyle: "medium", timeStyle: "short", timeZone: "Asia/Kolkata",
}).format(new Date(value)) : "—";
const caption = (value) => (value || "idle").toLowerCase().replaceAll("_", " ");
const clone = (schedule) => ({ enabled: schedule.enabled, time: schedule.time,
  days: [...schedule.days], arguments: { ...schedule.arguments } });

export default function ScraperScheduler() {
  const [data, setData] = useState(null);
  const [drafts, setDrafts] = useState({});
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [receivedAt, setReceivedAt] = useState(null);
  const dirty = useRef(new Set());
  const mounted = useRef(true);
  const requested = useRef(0);
  const accepted = useRef(0);

  const refresh = useCallback(async (signal) => {
    const requestId = ++requested.current;
    try {
      const response = await api.get("/commerce/scrapers", { signal });
      if (!mounted.current || requestId < accepted.current) return;
      accepted.current = requestId;
      setData(response.data);
      setError("");
      setReceivedAt(new Date().toISOString());
      setDrafts((current) => {
        const next = { ...current };
        for (const scraper of response.data.scrapers) {
          if (!dirty.current.has(scraper.id)) next[scraper.id] = clone(scraper.schedule);
        }
        return next;
      });
    } catch (failure) {
      if (mounted.current && failure.code !== "ERR_CANCELED" && requestId >= accepted.current) {
        accepted.current = requestId;
        setError(message(failure));
      }
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    const controller = new AbortController();
    let timer;
    let stopped = false;
    const poll = async () => {
      await refresh(controller.signal);
      if (!stopped) timer = setTimeout(poll, 10000);
    };
    poll();
    return () => {
      stopped = true;
      mounted.current = false;
      controller.abort();
      clearTimeout(timer);
    };
  }, [refresh]);

  const edit = (id, change) => {
    dirty.current.add(id);
    setDrafts((current) => ({ ...current, [id]: { ...current[id], ...change } }));
  };
  const editArgument = (id, key, kind, raw) => {
    dirty.current.add(id);
    setDrafts((current) => {
      const args = { ...current[id].arguments };
      if (raw === "") delete args[key];
      else if (["pages", "scrolls", "limit"].includes(kind)) args[key] = Number(raw);
      else if (kind === "list") args[key] = raw.split(",").map((value) => value.trim()).filter(Boolean);
      else args[key] = raw;
      return { ...current, [id]: { ...current[id], arguments: args } };
    });
  };
  const act = async (id, action, options = {}) => {
    setBusy(id);
    setNotice("");
    try {
      const response = await action();
      if (!mounted.current) return;
      if (options.saved) dirty.current.delete(id);
      if (options.pause || id === "all") setDrafts((current) => Object.fromEntries(
        Object.entries(current).map(([key, value]) => [key, key === id || id === "all" ? { ...value, enabled: false } : value])
      ));
      setNotice(response?.data?.publication_confirmed === false
        ? "The run is recorded. Broker confirmation is pending; it will be retried using the same run."
        : "Scraper controls updated.");
      await refresh();
    } catch (failure) {
      if (mounted.current) setNotice(message(failure));
    } finally {
      if (mounted.current) setBusy(null);
    }
  };

  return (
    <main className="min-h-screen bg-blue-gray-50/50 p-4 md:p-6">
      <header className="mb-6 flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-xs font-bold uppercase tracking-widest text-blue-600">Data collection</p>
          <h1 className="mt-2 text-3xl font-bold text-blue-gray-900">Commerce scraper schedules</h1>
          <p className="mt-2 max-w-3xl text-sm text-blue-gray-600">
            Manage eight independent product collectors. All schedule times are in IST.
            Pausing a schedule prevents future runs; stopping a run preserves completed writes.
          </p>
        </div>
        <button type="button" disabled={!data || !!busy || !!error}
          onClick={() => act("all", () => api.post("/commerce/scrapers/pause-all", {}))}
          className="rounded-lg border border-blue-gray-300 bg-white px-4 py-2 text-sm font-semibold disabled:opacity-40">
          Pause all schedules
        </button>
      </header>

      {error && <div role="alert" className="mb-4 rounded-lg border border-red-200 bg-red-50 p-4 text-sm text-red-800">
        {error} {receivedAt && `Last response: ${date(receivedAt)}. Current status is unavailable.`}
        <button type="button" className="ml-3 underline" onClick={() => refresh()}>Retry</button>
      </div>}
      {notice && <p role="status" className="mb-4 rounded-lg bg-blue-50 p-3 text-sm text-blue-900">{notice}</p>}
      {!data && !error && <p role="status">Loading scraper status…</p>}
      {data && <>
        {!data.enabled && <p className="mb-4 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
          Live collection is disabled for this deployment. Settings can be prepared, but runs and schedule activation remain unavailable.
        </p>}
        <div className="mb-5 flex flex-wrap gap-x-6 gap-y-1 text-xs text-blue-gray-600">
          <span>Maximum simultaneous runs: {data.max_parallel}</span>
          <span>Scheduler heartbeat: {date(data.dispatcher_heartbeat)}</span>
          <span>Last response: {date(receivedAt)}</span>
        </div>
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
          {data.scrapers.map((scraper) => {
            const draft = drafts[scraper.id];
            if (!draft) return null;
            const active = scraper.active_run;
            const run = active || scraper.last_run;
            const pending = !!busy || !!error;
            const canRun = data.enabled && scraper.readiness.ready && !active && !pending;
            const isDirty = dirty.current.has(scraper.id);
            return <article key={scraper.id} className="rounded-xl border border-blue-gray-100 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between gap-3">
                <h2 className="text-xl font-semibold text-blue-gray-900">{scraper.name}</h2>
                <span className="rounded-full bg-blue-gray-50 px-3 py-1 text-xs font-semibold capitalize">
                  {caption(active?.status || (scraper.schedule.enabled ? "scheduled" : "disabled"))}
                </span>
              </div>
              {!scraper.readiness.ready && <p className="mt-3 text-sm text-amber-800">{scraper.readiness.reason}</p>}
              {scraper.id === "jiomart" && <p className="mt-2 text-xs text-blue-gray-600">The existing source is configured for Mumbai, 400001.</p>}
              {["blinkit", "zepto", "dmart"].includes(scraper.id) && <p className="mt-2 text-xs text-blue-gray-600">
                One delivery pincode per run. The current source table stores a product snapshot without separate location prices.
              </p>}
              <dl className="mt-4 grid grid-cols-2 gap-2 text-sm">
                <dt className="text-blue-gray-500">Next scheduled start</dt><dd>{date(scraper.next_run)}</dd>
                <dt className="text-blue-gray-500">Last run</dt><dd>{caption(scraper.last_run?.status || "no runs yet")}</dd>
                <dt className="text-blue-gray-500">Last heartbeat</dt><dd>{date(run?.heartbeat_at)}</dd>
              </dl>
              {run && <section aria-label={`${scraper.name} run progress`} className="mt-4 rounded-lg bg-blue-gray-50 p-3 text-sm">
                <p>{run.phase}</p>
                {run.progress != null && <progress className="mt-2 h-2 w-full" value={run.progress} max="100" aria-label="Collection progress" />}
                <div className="mt-2 flex flex-wrap gap-4 text-xs">
                  <span>Inserted: {run.counts?.inserted ?? 0}</span>
                  <span>Updated: {run.counts?.updated ?? 0}</span>
                  <span>Rejected: {run.counts?.rejected ?? 0}</span>
                </div>
                {run.reason && <p className="mt-2 text-amber-900">{run.reason}</p>}
              </section>}
              <div className="mt-4 flex flex-wrap gap-2">
                <button type="button" disabled={!canRun}
                  onClick={() => act(scraper.id, () => api.post(`/commerce/scrapers/${scraper.id}/run`, { arguments: draft.arguments }))}
                  className="rounded-lg bg-blue-600 px-3 py-2 text-sm font-semibold text-white disabled:opacity-40">Run now</button>
                <button type="button" disabled={!scraper.schedule.enabled || pending}
                  onClick={() => act(scraper.id, () => api.put(`/commerce/scrapers/${scraper.id}/schedule`, { ...clone(scraper.schedule), enabled: false }), { pause: true })}
                  className="rounded-lg border px-3 py-2 text-sm disabled:opacity-40">Pause schedule</button>
                <button type="button" disabled={!active || active.stop_requested || pending}
                  onClick={() => act(scraper.id, () => api.post(`/commerce/scrapers/${scraper.id}/stop`, {}))}
                  className="rounded-lg border border-red-200 px-3 py-2 text-sm text-red-700 disabled:opacity-40">Stop current run</button>
              </div>
              <details className="mt-5 border-t pt-4">
                <summary className="cursor-pointer text-sm font-semibold">Schedule and collection settings {isDirty && "· Unsaved changes"}</summary>
                <form className="mt-4 space-y-4" onSubmit={(event) => {
                  event.preventDefault();
                  act(scraper.id, () => api.put(`/commerce/scrapers/${scraper.id}/schedule`, draft), { saved: true });
                }}>
                  <label className="flex items-center gap-2 text-sm">
                    <input type="checkbox" checked={draft.enabled} disabled={pending || (!draft.enabled && (!data.enabled || !scraper.readiness.ready))}
                      onChange={(event) => edit(scraper.id, { enabled: event.target.checked })} />Enable schedule
                  </label>
                  <label className="block text-sm">Start time (IST)
                    <input type="time" required value={draft.time} disabled={pending}
                      onChange={(event) => edit(scraper.id, { time: event.target.value })}
                      className="ml-3 rounded border px-2 py-1" />
                  </label>
                  <fieldset><legend className="mb-2 text-sm">Run on</legend>
                    <div className="flex flex-wrap gap-3">{DAYS.map((day, index) => <label key={day} className="flex gap-1 text-sm">
                      <input type="checkbox" disabled={pending} checked={draft.days.includes(index)}
                        onChange={(event) => edit(scraper.id, { days: event.target.checked ? [...draft.days, index].sort() : draft.days.filter((d) => d !== index) })} />{day}
                    </label>)}</div>
                  </fieldset>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">{Object.entries(scraper.fields).map(([key, kind]) => {
                    const value = draft.arguments[key];
                    return <label key={key} className="block text-sm">{LABELS[key] || key}{scraper.required.includes(key) && " *"}
                      {kind === "bool" ? <input type="checkbox" checked={!!value} disabled={pending} className="ml-2"
                        onChange={(event) => editArgument(scraper.id, key, kind, event.target.checked)} />
                        : Array.isArray(kind) ? <select value={value || ""} disabled={pending}
                          onChange={(event) => editArgument(scraper.id, key, kind, event.target.value)} className="mt-1 w-full rounded border p-2">
                          {kind.map((option) => <option key={option} value={option}>{option}</option>)}
                        </select> : <input value={Array.isArray(value) ? value.join(", ") : value ?? ""} disabled={pending}
                          type={["pages", "scrolls", "limit"].includes(kind) ? "number" : "text"}
                          min={1} max={kind === "limit" ? 100 : kind === "scrolls" ? 200 : 20}
                          required={draft.enabled && scraper.required.includes(key)}
                          onChange={(event) => editArgument(scraper.id, key, kind, event.target.value)}
                          className="mt-1 w-full rounded border p-2" />}
                    </label>;
                  })}</div>
                  <button type="submit" disabled={pending || !isDirty}
                    className="rounded-lg border border-blue-300 px-4 py-2 text-sm font-semibold text-blue-800 disabled:opacity-40">Save settings</button>
                </form>
              </details>
              <details className="mt-4 border-t pt-3"><summary className="cursor-pointer text-sm font-semibold">Recent runs</summary>
                {!scraper.history.length ? <p className="mt-3 text-sm text-blue-gray-500">No recorded runs.</p> : <ul className="mt-3 space-y-3">
                  {scraper.history.map((item) => <li key={item.run_id} className="text-sm">
                    <span className="font-medium capitalize">{caption(item.status)}</span> · {date(item.created_at)}
                    <span className="ml-2 text-xs text-blue-gray-500">{item.counts.inserted} inserted, {item.counts.updated} updated</span>
                    {item.reason && <p className="text-xs text-amber-900">{item.reason}</p>}
                  </li>)}
                </ul>}
              </details>
            </article>;
          })}
        </div>
      </>}
    </main>
  );
}
