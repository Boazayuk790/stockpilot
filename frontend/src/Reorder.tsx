import { useState } from "react";

import { useApi } from "./hooks";
import type { Page } from "./inventory-api";
import Pager, { PAGE_SIZE } from "./Pager";

type Reason = "no_supplier" | "no_lead_time" | "no_forecast" | "no_demand";

interface Item {
  product_id: string;
  sku: string;
  name: string;
  on_hand: number;
  incoming: number;
  daily_forecast: number | null;
  counted_days: number;
  lead_time_days: number | null;
  days_of_cover: number | null;
  status: "reorder" | "ok" | "no_suggestion";
  reason: Reason | null;
  suggested_quantity: number | null;
  target_stock: number | null;
}

interface ReorderPage extends Page<Item> {
  window_days: number;
  review_days: number;
  buffer_days: number;
}

const REASONS: Record<Reason, string> = {
  no_supplier: "No active supplier",
  no_lead_time: "Supplier has no lead time",
  no_forecast: "Not enough history to forecast",
  no_demand: "No recent demand",
};

function suggestion(item: Item): string {
  if (item.status === "reorder") return `Order ${item.suggested_quantity}`;
  if (item.status === "ok") return "No order needed";
  return item.reason ? REASONS[item.reason] : "No suggestion";
}

export default function Reorder() {
  const [offset, setOffset] = useState(0);
  const { data, failed } = useApi<ReorderPage>(
    `/reorder-suggestions?limit=${PAGE_SIZE}&offset=${offset}`,
  );

  return (
    <section className="space-y-4">
      {failed && (
        <p role="alert" className="text-sm text-red-700">
          Could not load reorder suggestions.
        </p>
      )}
      {data && data.total === 0 && <p className="text-sm text-slate-600">No active products.</p>}
      {data && data.items.length > 0 && (
        <>
          <p className="text-sm text-slate-600">
            Check once a week. An order tops stock up to cover the lead time, {data.review_days}{" "}
            days until your next check and {data.buffer_days} buffer days. These suggestions have
            not yet been tested against real outcomes.
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b text-slate-600">
                <tr>
                  <th className="py-2">Product</th>
                  <th>On hand</th>
                  <th>Incoming</th>
                  <th>Forecast per day</th>
                  <th>Days counted</th>
                  <th>Lead time (days)</th>
                  <th>Days of cover</th>
                  <th>Target</th>
                  <th>Suggestion</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.items.map((i) => (
                  <tr key={i.product_id}>
                    <td className="py-2">
                      {i.name} <span className="text-slate-500">({i.sku})</span>
                    </td>
                    <td>{i.on_hand}</td>
                    <td>{i.incoming}</td>
                    <td>{i.daily_forecast === null ? "No forecast" : i.daily_forecast.toFixed(2)}</td>
                    <td>
                      {i.counted_days} of {data.window_days}
                    </td>
                    <td>{i.lead_time_days ?? "Not set"}</td>
                    <td>{i.days_of_cover === null ? "Unknown" : i.days_of_cover.toFixed(1)}</td>
                    <td>{i.target_stock ?? "Unknown"}</td>
                    <td className={i.status === "reorder" ? "font-medium" : ""}>{suggestion(i)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager total={data.total} offset={offset} onChange={setOffset} />
        </>
      )}
    </section>
  );
}
