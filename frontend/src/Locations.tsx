import { useState, type FormEvent } from "react";

import { api, type Me } from "./api";
import { useApi } from "./hooks";
import { detailMessage, type LocationRow } from "./inventory-api";
import { atLeast } from "./roles";

export default function Locations({ me }: { me: Me }) {
  const canWrite = atLeast(me.role, "manager");
  const [name, setName] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const { data, failed } = useApi<LocationRow[]>("/locations", reloadKey);

  async function run(action: () => Promise<unknown>) {
    setError(null);
    try {
      await action();
      setReloadKey((k) => k + 1);
    } catch (err) {
      setError(detailMessage(err));
    }
  }

  function add(e: FormEvent) {
    e.preventDefault();
    void run(async () => {
      await api("/locations", { method: "POST", body: { name } });
      setName("");
    });
  }

  return (
    <section className="space-y-4">
      {canWrite && (
        <form onSubmit={add} className="flex gap-2">
          <input
            className="rounded border border-slate-300 px-3 py-2"
            placeholder="New location name"
            required
            maxLength={120}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <button className="rounded bg-slate-900 px-4 py-2 text-white">Add location</button>
        </form>
      )}
      {(error || failed) && (
        <p role="alert" className="text-sm text-red-700">
          {error ?? "Could not load locations."}
        </p>
      )}
      <ul className="divide-y">
        {data?.map((l) => (
          <li key={l.id} className="flex items-center justify-between py-2">
            <span className={l.is_active ? "" : "text-slate-400"}>
              {l.name}
              {l.is_default && (
                <span className="ml-2 rounded bg-slate-100 px-2 py-0.5 text-xs">Default</span>
              )}
            </span>
            {canWrite && !l.is_default && (
              <button
                className="text-sm underline"
                onClick={() =>
                  void run(() =>
                    api(`/locations/${l.id}`, {
                      method: "PATCH",
                      body: { is_active: !l.is_active },
                    }),
                  )
                }
              >
                {l.is_active ? "Deactivate" : "Activate"}
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}