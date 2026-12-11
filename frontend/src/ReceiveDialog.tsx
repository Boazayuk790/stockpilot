import { useState, type FormEvent } from "react";

import { ApiError, api } from "./api";
import { useApi } from "./hooks";
import { detailMessage, newKey, type LocationRow } from "./inventory-api";

export interface ReceiveLine {
  product_id: string;
  sku: string;
  name: string;
  quantity: number;
  received_quantity: number;
}

interface Props {
  orderId: string;
  lines: ReceiveLine[];
  onClose: () => void;
  onDone: () => void;
}

const input = "w-full rounded border border-slate-300 px-3 py-2";

export default function ReceiveDialog({ orderId, lines, onClose, onDone }: Props) {
  const open = lines.filter((l) => l.quantity > l.received_quantity);
  const { data: locations, failed } = useApi<LocationRow[]>("/locations");
  const [picked, setPicked] = useState("");
  const [typed, setTyped] = useState<Record<string, string>>({});
  // The key belongs to one exact payload. Retrying the same payload reuses it, so a lost
  // response can never receive twice. Any changed quantity or location gets a new key.
  const [attempt, setAttempt] = useState(() => ({ sig: null as string | null, key: newKey() }));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const active = (locations ?? []).filter((l) => l.is_active);
  const location = picked || active.find((l) => l.is_default)?.id || active[0]?.id || "";

  function friendly(err: unknown): string {
    if (!(err instanceof ApiError)) {
      return "Network problem. Retrying is safe: the same request will not receive twice.";
    }
    let message = detailMessage(err);
    for (const l of lines) message = message.split(l.product_id).join(l.sku);
    return message;
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    const chosen: { product_id: string; quantity: number }[] = [];
    for (const l of open) {
      const outstanding = l.quantity - l.received_quantity;
      const n = Number(typed[l.product_id] ?? outstanding);
      if (!Number.isInteger(n) || n < 0 || n > outstanding) {
        setError(`${l.sku}: enter a whole number from 0 to ${outstanding}.`);
        return;
      }
      if (n > 0) chosen.push({ product_id: l.product_id, quantity: n });
    }
    if (chosen.length === 0) {
      setError("Enter a quantity above zero for at least one line.");
      return;
    }
    const body = { location_id: location, lines: chosen };
    const sig = JSON.stringify(body);
    const key = attempt.sig !== null && attempt.sig !== sig ? newKey() : attempt.key;
    setAttempt({ sig, key });
    setBusy(true);
    setError(null);
    try {
      await api(`/purchase-orders/${orderId}/receive`, {
        method: "POST",
        body,
        headers: { "Idempotency-Key": key },
      });
      onDone();
    } catch (err) {
      setError(friendly(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Receive goods"
      className="fixed inset-0 flex items-center justify-center bg-black/40 p-4"
    >
      <form onSubmit={submit} className="w-full max-w-md space-y-3 rounded bg-white p-5">
        <h2 className="text-lg font-semibold">Receive goods</h2>
        {failed && <p className="text-sm text-red-700">Could not load locations.</p>}
        <label className="block text-sm">
          Location
          <select className={input} value={location} onChange={(e) => setPicked(e.target.value)}>
            {active.map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
              </option>
            ))}
          </select>
        </label>
        <table className="w-full text-left text-sm">
          <thead className="border-b text-slate-600">
            <tr>
              <th className="py-1">Product</th>
              <th className="text-right">Outstanding</th>
              <th className="text-right">Receive now</th>
            </tr>
          </thead>
          <tbody className="divide-y">
            {open.map((l) => {
              const outstanding = l.quantity - l.received_quantity;
              return (
                <tr key={l.product_id}>
                  <td className="py-1">
                    {l.name} <span className="text-slate-500">({l.sku})</span>
                  </td>
                  <td className="text-right">{outstanding}</td>
                  <td className="text-right">
                    <input
                      className="w-24 rounded border border-slate-300 px-2 py-1 text-right"
                      type="number"
                      min={0}
                      max={outstanding}
                      step={1}
                      aria-label={`Quantity to receive for ${l.sku}`}
                      value={typed[l.product_id] ?? String(outstanding)}
                      onChange={(e) => setTyped({ ...typed, [l.product_id]: e.target.value })}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="text-xs text-slate-500">Set a line to 0 to skip it.</p>
        {error && (
          <p role="alert" className="text-sm text-red-700">
            {error}
          </p>
        )}
        <div className="flex gap-3">
          <button
            className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50"
            disabled={busy || !location}
          >
            Confirm receipt
          </button>
          <button type="button" className="text-sm underline" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}