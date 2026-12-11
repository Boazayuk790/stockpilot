import { useState } from "react";

import { api, type Me } from "./api";
import { useApi } from "./hooks";
import { detailMessage, type Page } from "./inventory-api";
import Pager, { PAGE_SIZE } from "./Pager";
import ReceiveDialog from "./ReceiveDialog";
import { atLeast } from "./roles";
import { navigate, useRoute } from "./route";

type Status = "draft" | "ordered" | "partially_received" | "received" | "cancelled";

interface Summary {
  id: string;
  status: Status;
  supplier_name: string;
  currency: string;
  expected_date: string | null;
  created_at: string;
  item_count: number;
  total: number;
}
interface Item {
  id: string;
  product_id: string;
  sku: string;
  name: string;
  quantity: number;
  unit_cost: number;
  received_quantity: number;
  line_total: number;
}
interface Order extends Summary {
  note: string | null;
  ordered_at: string | null;
  items: Item[];
}

const STATUSES: Status[] = ["draft", "ordered", "partially_received", "received", "cancelled"];
const LABELS: Record<Status, string> = {
  draft: "Draft",
  ordered: "Ordered",
  partially_received: "Partially received",
  received: "Received",
  cancelled: "Cancelled",
};
const BADGE: Record<Status, string> = {
  draft: "bg-slate-100 text-slate-700",
  ordered: "bg-blue-100 text-blue-800",
  partially_received: "bg-amber-100 text-amber-800",
  received: "bg-green-100 text-green-800",
  cancelled: "bg-red-100 text-red-800",
};

/** Amounts are integer minor units. The currency decides how many decimals that means. */
function formatMoney(minor: number, currency: string): string {
  try {
    const fmt = new Intl.NumberFormat(undefined, { style: "currency", currency });
    const digits = fmt.resolvedOptions().maximumFractionDigits ?? 2;
    return fmt.format(minor / 10 ** digits);
  } catch {
    return `${minor} ${currency}`;
  }
}

function formatDate(value: string | null): string {
  if (!value) return "-";
  const [y, m, d] = value.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString(); // plain date: avoid UTC day shifts
}

function Badge({ status }: { status: Status }) {
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${BADGE[status]}`}>
      {LABELS[status]}
    </span>
  );
}

function lineState(item: Item): string {
  if (item.received_quantity === 0) return "Not received";
  return item.received_quantity >= item.quantity ? "Complete" : "Partial";
}

function Detail({ id, me, onBack }: { id: string; me: Me; onBack: () => void }) {
  const [reloadKey, setReloadKey] = useState(0);
  const [confirm, setConfirm] = useState<"place" | "cancel" | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [receiving, setReceiving] = useState(false);
  const { data, failed } = useApi<Order>(`/purchase-orders/${id}`, reloadKey);
  const ordered = data?.items.reduce((sum, i) => sum + i.quantity, 0) ?? 0;
  const received = data?.items.reduce((sum, i) => sum + i.received_quantity, 0) ?? 0;

  // UI convenience only. The server enforces every rule.
  const canPlace = data?.status === "draft" && atLeast(me.role, "manager");
  const canCancel =
    received === 0 &&
    ((data?.status === "draft" && atLeast(me.role, "staff")) ||
      (data?.status === "ordered" && atLeast(me.role, "manager")));
  const canReceive =
    (data?.status === "ordered" || data?.status === "partially_received") &&
    atLeast(me.role, "staff");

  async function act(kind: "place" | "cancel") {
    setBusy(true);
    setError(null);
    try {
      await api(`/purchase-orders/${id}/${kind}`, { method: "POST" });
    } catch (err) {
      setError(detailMessage(err));
    } finally {
      setConfirm(null);
      setBusy(false);
      setReloadKey((k) => k + 1); // always reload: the order may have changed under us
    }
  }

  return (
    <section className="space-y-4">
      <button className="text-sm underline" onClick={onBack}>
        Back to purchase orders
      </button>
      {failed && (
        <p role="alert" className="text-sm text-red-700">
          Could not load this purchase order.
        </p>
      )}
      {!data && !failed && <p className="text-sm text-slate-600">Loading...</p>}
      {data && (
        <>
          <header className="space-y-1">
            <div className="flex items-center gap-3">
              <h2 className="text-lg font-semibold">{data.supplier_name}</h2>
              <Badge status={data.status} />
            </div>
            <p className="text-sm text-slate-600">
              Created {new Date(data.created_at).toLocaleDateString()} · Expected{" "}
              {formatDate(data.expected_date)} · Currency {data.currency}
            </p>
            {data.note && <p className="text-sm">{data.note}</p>}
            <p className="text-sm font-medium">
              Received {received} of {ordered} units
              {data.status === "partially_received" && ` (${ordered - received} outstanding)`}
            </p>
          <div className="flex flex-wrap items-center gap-3 pt-2 text-sm">
              {canPlace && confirm !== "place" && (
                <button
                  className="rounded bg-slate-900 px-3 py-1.5 text-white"
                  onClick={() => setConfirm("place")}
                >
                  Place order
                </button>
              )}
              {canReceive && (
                <button
                  className="rounded bg-slate-900 px-3 py-1.5 text-white"
                  onClick={() => setReceiving(true)}
                >
                  Receive goods
                </button>
              )}
              {canCancel && confirm !== "cancel" && (
                <button className="text-red-700 underline" onClick={() => setConfirm("cancel")}>
                  Cancel order
                </button>
              )}
              {confirm && (
                <span role="alertdialog" className="flex items-center gap-2">
                  {confirm === "place"
                    ? "Place this order with the supplier?"
                    : "Cancel this order? This cannot be undone."}
                  <button
                    className="rounded bg-slate-900 px-3 py-1.5 text-white disabled:opacity-50"
                    disabled={busy}
                    onClick={() => void act(confirm)}
                  >
                    Yes
                  </button>
                  <button className="underline" disabled={busy} onClick={() => setConfirm(null)}>
                    No
                  </button>
                </span>
              )}
            </div>
            {error && (
              <p role="alert" className="text-sm text-red-700">
                {error}
              </p>
            )}
            {receiving && (
              <ReceiveDialog
                orderId={id}
                lines={data.items}
                onClose={() => setReceiving(false)}
                onDone={() => {
                  setReceiving(false);
                  setReloadKey((k) => k + 1);
                }}
              />
            )}
          </header>
          {data.items.length === 0 ? (
            <p className="text-sm text-slate-600">This order has no items yet.</p>
          ) : (
            <table className="w-full text-left text-sm">
              <thead className="border-b text-slate-600">
                <tr>
                  <th className="py-2">Product</th>
                  <th className="text-right">Ordered</th>
                  <th className="text-right">Received</th>
                  <th className="text-right">Outstanding</th>
                  <th>Line status</th>
                  <th className="text-right">Unit cost</th>
                  <th className="text-right">Line total</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.items.map((i) => (
                  <tr key={i.id}>
                    <td className="py-2">
                      {i.name} <span className="text-slate-500">({i.sku})</span>
                    </td>
                    <td className="text-right">{i.quantity}</td>
                    <td className="text-right font-medium">{i.received_quantity}</td>
                    <td className="text-right">{Math.max(0, i.quantity - i.received_quantity)}</td>
                    <td>{lineState(i)}</td>
                    <td className="text-right">{formatMoney(i.unit_cost, data.currency)}</td>
                    <td className="text-right">{formatMoney(i.line_total, data.currency)}</td>
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr className="border-t font-medium">
                  <td className="py-2">Total</td>
                  <td className="text-right">{ordered}</td>
                  <td className="text-right">{received}</td>
                  <td className="text-right">{ordered - received}</td>
                  <td />
                  <td />
                  <td className="text-right">{formatMoney(data.total, data.currency)}</td>
                </tr>
              </tfoot>
            </table>
          )}
        </>
      )}
    </section>
  );
}

export default function PurchaseOrders({ me }: { me: Me }) {
  const [status, setStatus] = useState<Status | "">("");
  const [offset, setOffset] = useState(0);
  const [, selected = null] = useRoute();

  const path =
    `/purchase-orders?limit=${PAGE_SIZE}&offset=${offset}` + (status ? `&status=${status}` : "");
  const { data, failed } = useApi<Page<Summary>>(path);

  if (selected) return <Detail key={selected} id={selected} me={me} onBack={() => navigate("purchasing")} />;

  return (
    <section className="space-y-4">
      <label className="flex items-center gap-2 text-sm">
        Status
        <select
          className="rounded border border-slate-300 px-3 py-2"
          value={status}
          onChange={(e) => {
            setStatus(e.target.value as Status | "");
            setOffset(0);
          }}
        >
          <option value="">All</option>
          {STATUSES.map((s) => (
            <option key={s} value={s}>
              {LABELS[s]}
            </option>
          ))}
        </select>
      </label>
      {failed && (
        <p role="alert" className="text-sm text-red-700">
          Could not load purchase orders.
        </p>
      )}
      {!data && !failed && <p className="text-sm text-slate-600">Loading...</p>}
      {data && data.items.length === 0 && (
        <p className="text-sm text-slate-600">
          {status ? "No purchase orders with that status." : "No purchase orders yet."}
        </p>
      )}
      {data && data.items.length > 0 && (
        <table className="w-full text-left text-sm">
          <thead className="border-b text-slate-600">
            <tr>
              <th className="py-2">Supplier</th>
              <th>Status</th>
              <th className="text-right">Items</th>
              <th className="text-right">Total</th>
              <th>Expected</th>
              <th>Created</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {data.items.map((o) => (
              <tr key={o.id}>
                <td className="py-2">
                  <button className="underline" onClick={() => navigate("purchasing", o.id)}>
                    {o.supplier_name}
                  </button>
                </td>
                <td>
                  <Badge status={o.status} />
                </td>
                <td className="text-right">{o.item_count}</td>
                <td className="text-right">{formatMoney(o.total, o.currency)}</td>
                <td>{formatDate(o.expected_date)}</td>
                <td>{new Date(o.created_at).toLocaleDateString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {data && <Pager total={data.total} offset={offset} onChange={setOffset} />}
    </section>
  );
}