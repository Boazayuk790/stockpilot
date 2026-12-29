import { useState } from "react";

import { api, type Me } from "./api";
import { useApi } from "./hooks";
import { detailMessage, type Page } from "./inventory-api";
import { atLeast } from "./roles";

interface AlertRow {
  id: string;
  sku: string;
  product_name: string;
  status: "open" | "acknowledged" | "resolved";
  on_hand: number;
  reorder_point: number | null;
  kind: "low_stock" | "run_out_risk";
  incoming: number | null;
  daily_forecast: number | null;
  lead_time_days: number | null;
  opened_at: string;
}

function why(a: AlertRow): string {
  if (a.kind === "low_stock") return `At or below reorder point ${a.reorder_point}`;
  return `${a.incoming} incoming, ${a.daily_forecast?.toFixed(2)} sold a day, ${a.lead_time_days}-day lead time`;
}

export default function Alerts({ me }: { me: Me }) {
  const canAcknowledge = atLeast(me.role, "staff");
  const [reloadKey, setReloadKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const open = useApi<Page<AlertRow>>("/alerts?status=open&limit=100", reloadKey);
  const acknowledged = useApi<Page<AlertRow>>("/alerts?status=acknowledged&limit=100", reloadKey);
  const failed = open.failed || acknowledged.failed;
  const loaded = open.data !== null && acknowledged.data !== null;
  const rows = [...(open.data?.items ?? []), ...(acknowledged.data?.items ?? [])];

  async function acknowledge(id: string) {
    setError(null);
    try {
      await api(`/alerts/${id}/acknowledge`, { method: "POST" });
    } catch (err) {
      setError(detailMessage(err));
    }
    setReloadKey((k) => k + 1);
  }

  return (
    <section className="space-y-4">
      {(error || failed) && (
        <p role="alert" className="text-sm text-red-700">
          {error ?? "Could not load alerts."}
        </p>
      )}
      {loaded && rows.length === 0 && (
        <p className="text-sm text-slate-600">No active alerts.</p>
      )}
      {rows.length > 0 && (
        <table className="w-full text-left text-sm">
          <thead className="border-b text-slate-600">
            <tr>
              <th className="py-2">Product</th>
              <th>Warning</th>
              <th>On hand (last scan)</th>
              <th>Why</th>
              <th>Status</th>
              <th>Opened</th>
              {canAcknowledge && <th />}
            </tr>
          </thead>
          <tbody className="divide-y">
            {rows.map((a) => (
              <tr key={a.id}>
                <td className="py-2">
                  {a.product_name} <span className="text-slate-500">({a.sku})</span>
                </td>
                <td>{a.kind === "low_stock" ? "Low stock" : "May run out"}</td>
                <td>{a.on_hand}</td>
                <td>{why(a)}</td>
                <td>{a.status}</td>
                <td>{new Date(a.opened_at).toLocaleString()}</td>
                {canAcknowledge && (
                  <td className="text-right">
                    {a.status === "open" && (
                      <button className="underline" onClick={() => void acknowledge(a.id)}>
                        Acknowledge
                      </button>
                    )}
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