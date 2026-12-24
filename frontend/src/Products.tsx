import { useState, type FormEvent } from "react";

import { api, type Me } from "./api";
import { useApi } from "./hooks";
import { detailMessage, type Page, type Product, type Supplier } from "./inventory-api";
import Pager, { PAGE_SIZE } from "./Pager";
import { atLeast } from "./roles";

const input = "rounded border border-slate-300 px-3 py-2";

export default function Products({ me }: { me: Me }) {
  const canWrite = atLeast(me.role, "manager");
  const [query, setQuery] = useState("");
  const [applied, setApplied] = useState("");
  const [inactive, setInactive] = useState(false);
  const [offset, setOffset] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ sku: "", name: "", unit: "each", reorder: "0" });
  const reload = () => setReloadKey((k) => k + 1);

  const path =
    `/products?limit=${PAGE_SIZE}&offset=${offset}&include_inactive=${inactive}` +
    (applied ? `&q=${encodeURIComponent(applied)}` : "");
  const { data, failed } = useApi<Page<Product>>(path, reloadKey);
  const suppliers = useApi<Supplier[]>("/suppliers");

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      reload();
    } catch (err) {
      setError(detailMessage(err));
    }
  }

  function create(e: FormEvent) {
    e.preventDefault();
    void run(async () => {
      await api("/products", {
        method: "POST",
        body: {
          sku: form.sku,
          name: form.name,
          unit: form.unit,
          reorder_point: Number(form.reorder),
        },
      });
      setForm({ sku: "", name: "", unit: "each", reorder: "0" });
    });
  }

  function saveReorder(p: Product, value: string) {
    const n = Number(value);
    if (!Number.isInteger(n) || n < 0 || n === p.reorder_point) return;
    void run(() => api(`/products/${p.id}`, { method: "PATCH", body: { reorder_point: n } }));
  }

  return (
    <section className="space-y-4">
      {canWrite && (
        <form onSubmit={create} className="flex flex-wrap items-end gap-2">
          <input
            className={`${input} w-32`}
            placeholder="SKU"
            required
            maxLength={64}
            value={form.sku}
            onChange={(e) => setForm({ ...form, sku: e.target.value })}
          />
          <input
            className={`${input} w-56`}
            placeholder="Name"
            required
            maxLength={200}
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <input
            className={`${input} w-24`}
            placeholder="Unit"
            required
            maxLength={20}
            value={form.unit}
            onChange={(e) => setForm({ ...form, unit: e.target.value })}
          />
          <input
            className={`${input} w-28`}
            type="number"
            min={0}
            aria-label="Reorder point"
            title="Reorder point"
            value={form.reorder}
            onChange={(e) => setForm({ ...form, reorder: e.target.value })}
          />
          <button className="rounded bg-slate-900 px-4 py-2 text-white">Add product</button>
        </form>
      )}
      <form
        className="flex items-center gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(query.trim());
          setOffset(0);
        }}
      >
        <input
          className={`${input} w-64`}
          placeholder="Search SKU or name"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button className="text-sm underline">Search</button>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={inactive}
            onChange={(e) => {
              setInactive(e.target.checked);
              setOffset(0);
            }}
          />
          Show inactive
        </label>
      </form>
      {(error || failed || suppliers.failed) && (
        <p role="alert" className="text-sm text-red-700">
          {error ?? (failed ? "Could not load products." : "Could not load suppliers.")}
        </p>
      )}
      <table className="w-full text-left">
        <thead>
          <tr className="border-b">
            <th className="py-2">SKU</th>
            <th>Name</th>
            <th>Unit</th>
            <th>Supplier</th>
            <th>Reorder at</th>
            {canWrite && <th />}
          </tr>
        </thead>
        <tbody>
          {data?.items.map((p) => (
            <tr key={p.id} className={`border-b ${p.is_active ? "" : "text-slate-400"}`}>
              <td className="py-2">{p.sku}</td>
              <td>{p.name}</td>
              <td>{p.unit}</td>
              <td>
                {canWrite ? (
                  <select
                    className="rounded border border-slate-300 px-2 py-1"
                    aria-label={`Supplier for ${p.sku}`}
                    disabled={!suppliers.data}
                    value={p.supplier_id ?? ""}
                    onChange={(e) => {
                      const supplier_id = e.target.value || null;
                      void run(() =>
                        api(`/products/${p.id}`, { method: "PATCH", body: { supplier_id } }),
                      );
                    }}
                  >
                    <option value="">No supplier</option>
                    {suppliers.data
                      ?.filter((s) => s.is_active || s.id === p.supplier_id)
                      .map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.is_active ? s.name : `${s.name} (inactive)`}
                        </option>
                      ))}
                  </select>
                ) : (
                  (suppliers.data?.find((s) => s.id === p.supplier_id)?.name ?? "No supplier")
                )}
              </td>
              <td>
                {canWrite ? (
                  <input
                    key={`${p.id}-${p.reorder_point}`}
                    className="w-20 rounded border border-slate-300 px-2 py-1"
                    type="number"
                    min={0}
                    aria-label={`Reorder point for ${p.sku}`}
                    defaultValue={p.reorder_point}
                    onBlur={(e) => saveReorder(p, e.currentTarget.value)}
                  />
                ) : (
                  p.reorder_point
                )}
              </td>
              {canWrite && (
                <td>
                  <button
                    className="text-sm underline"
                    onClick={() =>
                      void run(() =>
                        api(`/products/${p.id}`, {
                          method: "PATCH",
                          body: { is_active: !p.is_active },
                        }),
                      )
                    }
                  >
                    {p.is_active ? "Deactivate" : "Activate"}
                  </button>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {data && data.items.length === 0 && <p className="text-slate-600">No products found.</p>}
      {data && <Pager total={data.total} offset={offset} onChange={setOffset} />}
    </section>
  );
}