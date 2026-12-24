import { useState, type FormEvent } from "react";

import { api, type Me } from "./api";
import { useApi } from "./hooks";
import { detailMessage, type Supplier } from "./inventory-api";
import { atLeast } from "./roles";

const input = "rounded border border-slate-300 px-3 py-2";
const EMPTY = { name: "", email: "", lead: "" };

export default function Suppliers({ me }: { me: Me }) {
  const canWrite = atLeast(me.role, "manager");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState(EMPTY);
  const { data, failed } = useApi<Supplier[]>("/suppliers", reloadKey);

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(detailMessage(err));
    }
    setReloadKey((k) => k + 1);
  }

  function create(e: FormEvent) {
    e.preventDefault();
    void run(async () => {
      await api("/suppliers", {
        method: "POST",
        body: {
          name: form.name,
          contact_email: form.email.trim() || null,
          lead_time_days: form.lead === "" ? null : Number(form.lead),
        },
      });
      setForm(EMPTY);
    });
  }

  function saveLead(s: Supplier, box: HTMLInputElement) {
    const days = box.value === "" ? null : Number(box.value);
    const invalid =
      box.validity.badInput ||
      (days !== null && (!Number.isInteger(days) || days < 0 || days > 365));
    if (invalid) {
      setError("Lead time must be a whole number from 0 to 365, or empty.");
      setReloadKey((k) => k + 1); // puts the saved value back in the box
      return;
    }
    if (days === s.lead_time_days) return;
    void run(() => api(`/suppliers/${s.id}`, { method: "PATCH", body: { lead_time_days: days } }));
  }

  return (
    <section className="space-y-4">
      {canWrite && (
        <form onSubmit={create} className="flex flex-wrap items-end gap-2">
          <input
            className={`${input} w-56`}
            placeholder="Supplier name"
            required
            maxLength={200}
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
          <input
            className={`${input} w-56`}
            type="email"
            placeholder="Contact email (optional)"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
          />
          <input
            className={`${input} w-44`}
            type="number"
            min={0}
            max={365}
            aria-label="Lead time in days"
            placeholder="Lead time (days)"
            value={form.lead}
            onChange={(e) => setForm({ ...form, lead: e.target.value })}
          />
          <button className="rounded bg-slate-900 px-4 py-2 text-white">Add supplier</button>
        </form>
      )}
      {(error || failed) && (
        <p role="alert" className="text-sm text-red-700">
          {error ?? "Could not load suppliers."}
        </p>
      )}
      {data && data.length === 0 && <p className="text-slate-600">No suppliers yet.</p>}
      {data && data.length > 0 && (
        <table className="w-full text-left">
          <thead>
            <tr className="border-b">
              <th className="py-2">Name</th>
              <th>Contact email</th>
              <th>Lead time (days)</th>
              {canWrite && <th />}
            </tr>
          </thead>
          <tbody>
            {data.map((s) => (
              <tr key={s.id} className={`border-b ${s.is_active ? "" : "text-slate-400"}`}>
                <td className="py-2">{s.name}</td>
                <td>{s.contact_email}</td>
                <td>
                  {canWrite ? (
                    <input
                      key={`${s.lead_time_days}-${reloadKey}`}
                      className="w-24 rounded border border-slate-300 px-2 py-1"
                      type="number"
                      min={0}
                      max={365}
                      aria-label={`Lead time in days for ${s.name}`}
                      placeholder="Not set"
                      defaultValue={s.lead_time_days ?? ""}
                      onBlur={(e) => saveLead(s, e.currentTarget)}
                    />
                  ) : (
                    (s.lead_time_days ?? "Not set")
                  )}
                </td>
                {canWrite && (
                  <td>
                    <button
                      className="text-sm underline"
                      onClick={() =>
                        void run(() =>
                          api(`/suppliers/${s.id}`, {
                            method: "PATCH",
                            body: { is_active: !s.is_active },
                          }),
                        )
                      }
                    >
                      {s.is_active ? "Deactivate" : "Activate"}
                    </button>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}