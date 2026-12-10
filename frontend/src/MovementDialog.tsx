import { useState, type FormEvent } from "react";

import { useApi } from "./hooks";
import {
  detailMessage,
  newKey,
  postMovement,
  type Level,
  type MovementKind,
  type ProductStock,
} from "./inventory-api";

const TITLES: Record<MovementKind, string> = {
  receipt: "Receive stock",
  sale: "Record sale",
  adjustment: "Adjust stock",
  transfer: "Transfer stock",
};
const input = "w-full rounded border border-slate-300 px-3 py-2";

interface Props {
  kind: MovementKind;
  product: Level;
  onClose: () => void;
  onDone: () => void;
}

export default function MovementDialog({ kind, product, onClose, onDone }: Props) {
  const { data, failed } = useApi<ProductStock>(`/stock/levels/${product.product_id}`);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [quantity, setQuantity] = useState("");
  const [reason, setReason] = useState("");
  // One key per attempt. Editing any field is a different request, so it gets a new key.
  const [key, setKey] = useState(newKey);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const locations = (data?.locations ?? []).filter((l) => l.is_active);
  const source =
    from || locations.find((l) => l.is_default)?.location_id || locations[0]?.location_id || "";
  const dest = to || locations.find((l) => l.location_id !== source)?.location_id || "";
  const needsTwo = kind === "transfer" && locations.length < 2;

  const edit = (set: (v: string) => void) => (v: string) => {
    set(v);
    setKey(newKey());
  };

  async function submit(e: FormEvent) {
    e.preventDefault();
    const qty = Number(quantity);
    const positiveOnly = kind !== "adjustment";
    if (!Number.isInteger(qty) || qty === 0 || (positiveOnly && qty < 0)) {
      setError(positiveOnly ? "Enter a whole number above zero." : "Enter a non-zero whole number.");
      return;
    }
    const note = reason.trim() || undefined;
    const body =
      kind === "transfer"
        ? {
            product_id: product.product_id,
            from_location_id: source,
            to_location_id: dest,
            quantity: qty,
            reason: note,
          }
        : { product_id: product.product_id, location_id: source, quantity: qty, reason: note };
    setBusy(true);
    setError(null);
    try {
      await postMovement(kind, body, key);
      onDone();
    } catch (err) {
      setError(detailMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const options = (exclude?: string) =>
    locations
      .filter((l) => l.location_id !== exclude)
      .map((l) => (
        <option key={l.location_id} value={l.location_id}>
          {l.name} ({l.on_hand} on hand)
        </option>
      ));

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={TITLES[kind]}
      className="fixed inset-0 flex items-center justify-center bg-black/40 p-4"
    >
      <form onSubmit={submit} className="w-full max-w-sm space-y-3 rounded bg-white p-5">
        <h2 className="text-lg font-semibold">{TITLES[kind]}</h2>
        <p className="text-sm text-slate-600">
          {product.sku} · {product.name}
        </p>
        {failed && <p className="text-sm text-red-700">Could not load locations.</p>}
        <label className="block text-sm">
          {kind === "transfer" ? "From" : "Location"}
          <select
            className={input}
            value={source}
            onChange={(e) => edit(setFrom)(e.target.value)}
          >
            {options(kind === "transfer" ? dest : undefined)}
          </select>
        </label>
        {kind === "transfer" && (
          <label className="block text-sm">
            To
            <select className={input} value={dest} onChange={(e) => edit(setTo)(e.target.value)}>
              {options(source)}
            </select>
          </label>
        )}
        {needsTwo && <p className="text-sm text-amber-700">Add a second location first.</p>}
        <label className="block text-sm">
          {kind === "adjustment" ? "Change (use a minus sign to remove)" : "Quantity"}
          <input
            className={input}
            type="number"
            step={1}
            required
            value={quantity}
            onChange={(e) => edit(setQuantity)(e.target.value)}
          />
        </label>
        <label className="block text-sm">
          Reason{kind === "adjustment" ? "" : " (optional)"}
          <input
            className={input}
            required={kind === "adjustment"}
            maxLength={500}
            value={reason}
            onChange={(e) => edit(setReason)(e.target.value)}
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-red-700">
            {error}
          </p>
        )}
        <div className="flex gap-3">
          <button
            className="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-50"
            disabled={busy || needsTwo || !source}
          >
            Confirm
          </button>
          <button type="button" className="text-sm underline" onClick={onClose}>
            Cancel
          </button>
        </div>
      </form>
    </div>
  );
}