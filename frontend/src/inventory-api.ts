import { ApiError, api } from "./api";

export interface Product {
  id: string;
  sku: string;
  name: string;
  category_id: string | null;
  supplier_id: string | null;
  unit: string;
  reorder_point: number;
  is_active: boolean;
  created_at: string;
}
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}
export interface Level {
  product_id: string;
  sku: string;
  name: string;
  reorder_point: number;
  on_hand: number;
  is_low: boolean;
}
export interface LocationLevel {
  location_id: string;
  name: string;
  is_default: boolean;
  is_active: boolean;
  on_hand: number;
}
export interface ProductStock extends Level {
  locations: LocationLevel[];
}
export interface LocationRow {
  id: string;
  name: string;
  is_default: boolean;
  is_active: boolean;
}
export type MovementKind = "receipt" | "sale" | "adjustment" | "transfer";

const PATHS: Record<MovementKind, string> = {
  receipt: "/stock/receipts",
  sale: "/stock/sales",
  adjustment: "/stock/adjustments",
  transfer: "/stock/transfers",
};

export function newKey(): string {
  return crypto.randomUUID();
}

export function postMovement(kind: MovementKind, body: unknown, key: string): Promise<unknown> {
  return api(PATHS[kind], { method: "POST", body, headers: { "Idempotency-Key": key } });
}

export function detailMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 403) return "Your role does not allow that.";
    if (err.status === 429) return "Too many requests. Wait a minute.";
    const detail = (err.body as { detail?: unknown } | null)?.detail;
    if (typeof detail === "string") return detail;
    if (err.status === 422) return "Check the values you entered.";
  }
  return "Something went wrong. Please try again.";
}

export interface Supplier {
  id: string;
  name: string;
  contact_email: string | null;
  lead_time_days: number | null;
  is_active: boolean;
}
