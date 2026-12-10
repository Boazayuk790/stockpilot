import { useState } from "react";

import type { Me } from "./api";
import { useApi } from "./hooks";
import type { Level, MovementKind, Page } from "./inventory-api";
import MovementDialog from "./MovementDialog";
import Pager, { PAGE_SIZE } from "./Pager";
import { atLeast } from "./roles";

const action = "rounded border border-slate-300 px-2 py-1 text-sm";

export default function Inventory({ me }: { me: Me }) {
  const [lowOnly, setLowOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [reloadKey, setReloadKey] = useState(0);
  const [open, setOpen] = useState<{ kind: MovementKind; product: Level } | null>(null);
  const { data, failed } = useApi<Page<Level>>(
    `/stock/levels?limit=${PAGE_SIZE}&offset=${offset}&low_only=${lowOnly}`,
    reloadKey,
  );
  const canMove = atLeast(me.role, "staff");
  const canAdjust = atLeast(me.role, "manager");

  return (
    <section className="space-y-4">
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={lowOnly}
          onChange={(e) => {
            setLowOnly(e.target.checked);
            setOffset(0);
          }}
        />
        Low stock only
      </label>
      {failed && (
        <p role="alert" className="text-sm text-red-700">
          Could not load inventory.
        </p>
      )}
      <table className="w-full text-left">
        <thead>
          <tr className="border-b">
            <th className="py-2">SKU</th>
            <th>Name</th>
            <th className="text-right">On hand</th>
            <th className="text-right">Reorder at</th>
            <th className="pl-4">Status</th>
            {canMove && <th>Actions</th>}
          </tr>
        </thead>
        <tbody>
          {data?.items.map((l) => (
            <tr key={l.product_id} className="border-b">
              <td className="py-2">{l.sku}</td>
              <td>{l.name}</td>
              <td className="text-right">{l.on_hand}</td>
              <td className="text-right">{l.reorder_point || "-"}</td>
              <td className="pl-4">
                {l.is_low ? (
                  <span className="rounded bg-red-100 px-2 py-0.5 text-xs text-red-800">Low</span>
                ) : (
                  <span className="text-xs text-slate-500">OK</span>
                )}
              </td>
              {canMove && (
                <td className="space-x-1 py-2">
                  <button className={action} onClick={() => setOpen({ kind: "receipt", product: l })}>
                    Receive
                  </button>
                  <button className={action} onClick={() => setOpen({ kind: "sale", product: l })}>
                    Sell
                  </button>
                  <button className={action} onClick={() => setOpen({ kind: "transfer", product: l })}>
                    Transfer
                  </button>
                  {canAdjust && (
                    <button
                      className={action}
                      onClick={() => setOpen({ kind: "adjustment", product: l })}
                    >
                      Adjust
                    </button>
                  )}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {data && data.items.length === 0 && (
        <p className="text-slate-600">
          {lowOnly ? "Nothing is low on stock." : "No products yet. Add some on the Products tab."}
        </p>
      )}
      {data && <Pager total={data.total} offset={offset} onChange={setOffset} />}
      {open && (
        <MovementDialog
          kind={open.kind}
          product={open.product}
          onClose={() => setOpen(null)}
          onDone={() => {
            setOpen(null);
            setReloadKey((k) => k + 1);
          }}
        />
      )}
    </section>
  );
}