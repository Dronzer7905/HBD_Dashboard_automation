import { useEffect, useMemo, useState } from "react";

const STORAGE_KEY = "hbd-attribute-standardizer-schemas";

const ATTRIBUTE_TYPES = [
  { value: "text", label: "Text" },
  { value: "number", label: "Number" },
  { value: "boolean", label: "Yes / No" },
  { value: "select", label: "Single choice" },
  { value: "multiselect", label: "Multiple choice" },
  { value: "date", label: "Date" },
];

const EXAMPLES = [
  {
    category: "Restaurant",
    fields: [
      { name: "Cuisines", type: "multiselect", options: ["North Indian", "Italian", "Pan-Asian"] },
      { name: "Cost for Two", type: "number" },
      { name: "Seating Capacity", type: "number" },
    ],
  },
  {
    category: "Kirana",
    fields: [
      { name: "Delivery Radius (km)", type: "number" },
      { name: "Barcodes", type: "text" },
      { name: "Home Delivery", type: "boolean" },
    ],
  },
  {
    category: "Plumber",
    fields: [
      { name: "Inspection Fee", type: "number" },
      { name: "30-day Warranty", type: "boolean" },
      { name: "Service Areas", type: "multiselect", options: ["Local", "City-wide"] },
    ],
  },
];

let nextFieldId = 0;

function makeField(values = {}) {
  const name = values.name || "";
  return {
    id: `attribute-${nextFieldId++}`,
    name,
    key: values.key || toKey(name),
    type: values.type || "text",
    required: Boolean(values.required),
    options: Array.isArray(values.options) ? values.options.join(", ") : "",
  };
}

function toKey(value) {
  return value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

function getSchema(category, fields) {
  return {
    version: 1,
    category: category.trim(),
    attributes: fields.map((field) => {
      const attribute = {
        key: field.key.trim(),
        label: field.name.trim(),
        type: field.type,
        required: field.required,
      };
      if (field.type === "select" || field.type === "multiselect") {
        attribute.options = field.options
          .split(",")
          .map((option) => option.trim())
          .filter(Boolean);
      }
      return attribute;
    }),
  };
}

function validateSchema(category, fields) {
  if (!category.trim()) return "Enter a category name before saving.";
  if (!fields.length) return "Add at least one attribute before saving.";

  const keys = new Set();
  for (const field of fields) {
    if (!field.name.trim() || !field.key.trim()) {
      return "Every attribute needs a name and a key.";
    }
    const key = field.key.trim().toLowerCase();
    if (keys.has(key)) return `The attribute key "${field.key}" is duplicated.`;
    keys.add(key);

    if (
      (field.type === "select" || field.type === "multiselect") &&
      !field.options.split(",").some((option) => option.trim())
    ) {
      return `Add at least one option for "${field.name}".`;
    }
  }
  return "";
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

export default function AttributeStandardizer() {
  const [category, setCategory] = useState("");
  const [fields, setFields] = useState([makeField()]);
  const [schemas, setSchemas] = useState([]);
  const [message, setMessage] = useState(null);

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem(STORAGE_KEY);
      if (!stored) return;
      const parsed = JSON.parse(stored);
      if (!Array.isArray(parsed)) {
        throw new Error("Saved schemas are not in the expected format.");
      }
      setSchemas(parsed);
    } catch (error) {
      setMessage({
        type: "error",
        text: `Could not load saved schemas from this browser: ${error.message}`,
      });
    }
  }, []);

  const preview = useMemo(
    () => JSON.stringify(getSchema(category, fields), null, 2),
    [category, fields],
  );

  const updateField = (id, changes) => {
    setFields((current) =>
      current.map((field) => {
        if (field.id !== id) return field;
        const updated = { ...field, ...changes };
        if (Object.prototype.hasOwnProperty.call(changes, "name")) {
          updated.key = toKey(changes.name);
        }
        return updated;
      }),
    );
    setMessage(null);
  };

  const loadSchema = (schema) => {
    setCategory(schema.category);
    setFields(schema.attributes.map((attribute) => makeField({
      name: attribute.label,
      key: attribute.key,
      type: attribute.type,
      required: attribute.required,
      options: attribute.options,
    })));
    setMessage(null);
  };

  const applyExample = (example) => {
    setCategory(example.category);
    setFields(example.fields.map((field) => makeField(field)));
    setMessage({
      type: "success",
      text: `${example.category} example loaded. Review it and save to keep it in this browser.`,
    });
  };

  const saveSchema = () => {
    const validationError = validateSchema(category, fields);
    if (validationError) {
      setMessage({ type: "error", text: validationError });
      return;
    }

    const schema = getSchema(category, fields);
    const nextSchemas = [
      ...schemas.filter(
        (saved) => saved.category.toLowerCase() !== schema.category.toLowerCase(),
      ),
      schema,
    ].sort((left, right) => left.category.localeCompare(right.category));

    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(nextSchemas));
      setSchemas(nextSchemas);
      setMessage({
        type: "success",
        text: `${schema.category} schema saved in this browser.`,
      });
    } catch (error) {
      setMessage({
        type: "error",
        text: `Could not save this schema in the browser: ${error.message}`,
      });
    }
  };

  const downloadSchema = () => {
    const validationError = validateSchema(category, fields);
    if (validationError) {
      setMessage({ type: "error", text: validationError });
      return;
    }

    const file = new Blob([preview], { type: "application/json" });
    const url = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${toKey(category) || "attribute-schema"}.json`;
    link.click();
    URL.revokeObjectURL(url);
    setMessage({ type: "success", text: "Schema JSON downloaded." });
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
              Dynamic Attribute Standardizer
            </h1>
            <p className="mt-2 max-w-3xl text-sm text-blue-gray-600">
              Define reusable, typed attributes for each business category and
              preview the schema as JSON.
            </p>
          </div>
          <span className="rounded-full bg-blue-100 px-3 py-1 text-xs font-bold text-blue-800">
            AR-1.8
          </span>
        </div>
      </header>

      <StatusMessage message={message} onDismiss={() => setMessage(null)} />

      <section className="mb-5 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
        Schemas are saved only in this browser. Download the JSON to share them;
        backend persistence is not connected on this screen.
      </section>

      <div className="mb-5 grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(250px,0.7fr)]">
        <section className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-sm">
          <label
            htmlFor="schema-category"
            className="mb-2 block text-sm font-semibold text-blue-gray-800"
          >
            Business category
          </label>
          <input
            id="schema-category"
            list="saved-schema-categories"
            value={category}
            onChange={(event) => {
              setCategory(event.target.value);
              setMessage(null);
            }}
            maxLength={100}
            placeholder="e.g. Restaurant, Kirana, Plumber"
            className="w-full rounded-md border border-blue-gray-200 px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
          />
          <datalist id="saved-schema-categories">
            {schemas.map((schema) => (
              <option key={schema.category} value={schema.category} />
            ))}
          </datalist>
          <label
            htmlFor="saved-schemas"
            className="mb-2 mt-4 block text-sm font-semibold text-blue-gray-800"
          >
            Load saved schema
          </label>
          <select
            id="saved-schemas"
            value=""
            onChange={(event) => {
              const schema = schemas.find(
                (saved) => saved.category === event.target.value,
              );
              if (schema) loadSchema(schema);
            }}
            className="w-full rounded-md border border-blue-gray-200 bg-white px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
          >
            <option value="">Choose a saved category</option>
            {schemas.map((schema) => (
              <option key={schema.category} value={schema.category}>
                {schema.category}
              </option>
            ))}
          </select>
        </section>

        <section className="rounded-xl border border-blue-gray-100 bg-white p-4 shadow-sm">
          <h2 className="text-sm font-semibold text-blue-gray-800">
            Start with an example
          </h2>
          <p className="mt-1 text-xs text-blue-gray-500">
            Load a starter schema, then customize its fields.
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {EXAMPLES.map((example) => (
              <button
                key={example.category}
                type="button"
                onClick={() => applyExample(example)}
                className="rounded-full border border-blue-gray-200 px-3 py-1.5 text-xs font-semibold text-blue-gray-700 hover:border-blue-400 hover:bg-blue-50"
              >
                {example.category}
              </button>
            ))}
          </div>
        </section>
      </div>

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1.3fr)_minmax(320px,0.8fr)]">
        <section className="rounded-xl border border-blue-gray-100 bg-white shadow-sm">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-blue-gray-100 p-4">
            <div>
              <h2 className="font-semibold text-blue-gray-900">Attributes</h2>
              <p className="mt-1 text-xs text-blue-gray-500">
                Add fields, choose their value type, and mark required values.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setFields((current) => [...current, makeField()])}
              className="rounded-md border border-blue-300 px-3 py-2 text-sm font-semibold text-blue-700 hover:bg-blue-50"
            >
              + Add attribute
            </button>
          </div>

          <div className="space-y-3 p-4">
            {fields.length === 0 && (
              <p className="rounded-md border border-dashed border-blue-gray-300 p-6 text-center text-sm text-blue-gray-500">
                No attributes yet. Add one to start building this schema.
              </p>
            )}
            {fields.map((field, index) => (
              <article
                key={field.id}
                className="rounded-lg border border-blue-gray-100 bg-blue-gray-50/40 p-4"
              >
                <div className="mb-3 flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-blue-gray-800">
                    Attribute {index + 1}
                  </h3>
                  <button
                    type="button"
                    onClick={() =>
                      setFields((current) =>
                        current.filter((item) => item.id !== field.id),
                      )
                    }
                    className="text-xs font-semibold text-red-700 hover:underline"
                    aria-label={`Remove attribute ${index + 1}`}
                  >
                    Remove
                  </button>
                </div>

                <div className="grid gap-3 sm:grid-cols-2">
                  <label className="block text-xs font-semibold text-blue-gray-700">
                    Display name
                    <input
                      value={field.name}
                      onChange={(event) =>
                        updateField(field.id, { name: event.target.value })
                      }
                      maxLength={100}
                      placeholder="e.g. Cost for Two"
                      className="mt-1 w-full rounded-md border border-blue-gray-200 bg-white px-3 py-2 text-sm font-normal outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
                    />
                  </label>
                  <label className="block text-xs font-semibold text-blue-gray-700">
                    Schema key
                    <input
                      value={field.key}
                      onChange={(event) =>
                        updateField(field.id, { key: toKey(event.target.value) })
                      }
                      maxLength={100}
                      placeholder="cost_for_two"
                      className="mt-1 w-full rounded-md border border-blue-gray-200 bg-white px-3 py-2 font-mono text-sm font-normal outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
                    />
                  </label>
                  <label className="block text-xs font-semibold text-blue-gray-700">
                    Value type
                    <select
                      value={field.type}
                      onChange={(event) =>
                        updateField(field.id, { type: event.target.value })
                      }
                      className="mt-1 w-full rounded-md border border-blue-gray-200 bg-white px-3 py-2 text-sm font-normal outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
                    >
                      {ATTRIBUTE_TYPES.map((type) => (
                        <option key={type.value} value={type.value}>
                          {type.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-2 self-end pb-2 text-sm text-blue-gray-700">
                    <input
                      type="checkbox"
                      checked={field.required}
                      onChange={(event) =>
                        updateField(field.id, { required: event.target.checked })
                      }
                      className="h-4 w-4 rounded border-blue-gray-300 text-blue-600 focus:ring-blue-500"
                    />
                    Required
                  </label>
                  {(field.type === "select" || field.type === "multiselect") && (
                    <label className="block text-xs font-semibold text-blue-gray-700 sm:col-span-2">
                      Options
                      <input
                        value={field.options}
                        onChange={(event) =>
                          updateField(field.id, { options: event.target.value })
                        }
                        placeholder="Comma-separated, e.g. North Indian, Italian, Pan-Asian"
                        className="mt-1 w-full rounded-md border border-blue-gray-200 bg-white px-3 py-2 text-sm font-normal outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
                      />
                    </label>
                  )}
                </div>
              </article>
            ))}
          </div>

          <div className="flex flex-wrap justify-end gap-2 border-t border-blue-gray-100 p-4">
            <button
              type="button"
              onClick={downloadSchema}
              className="rounded-md border border-blue-gray-300 px-4 py-2 text-sm font-semibold text-blue-gray-800 hover:bg-blue-gray-50"
            >
              Download JSON
            </button>
            <button
              type="button"
              onClick={saveSchema}
              className="rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700"
            >
              Save in this browser
            </button>
          </div>
        </section>

        <section className="overflow-hidden rounded-xl border border-blue-gray-800 bg-slate-950 shadow-sm">
          <div className="border-b border-slate-800 px-4 py-3">
            <h2 className="font-semibold text-white">Schema preview</h2>
            <p className="mt-1 text-xs text-slate-400">
              Updates as you edit the attribute definitions.
            </p>
          </div>
          <pre className="max-h-[38rem] overflow-auto p-4 text-xs leading-5 text-emerald-200">
            <code>{preview}</code>
          </pre>
        </section>
      </div>
    </main>
  );
}
