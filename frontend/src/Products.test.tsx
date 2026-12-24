import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Role } from "./api";
import Products from "./Products";

const mocks = vi.hoisted(() => ({ api: vi.fn() }));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, api: mocks.api };
});

const ACME = { id: "s-1", name: "Acme", contact_email: null, lead_time_days: 7, is_active: true };
const OLD = { ...ACME, id: "s-2", name: "Oldco", is_active: false };
const PRODUCT = {
  id: "p-1",
  sku: "SKU-1",
  name: "Widget",
  category_id: null,
  supplier_id: null as string | null,
  unit: "each",
  reorder_point: 15,
  is_active: true,
  created_at: "2026-12-01T00:00:00Z",
};

function show(supplierId: string | null, role: Role = "manager") {
  mocks.api.mockImplementation((path: string) =>
    Promise.resolve(
      path === "/suppliers"
        ? [ACME, OLD]
        : { items: [{ ...PRODUCT, supplier_id: supplierId }], total: 1, limit: 20, offset: 0 },
    ),
  );
  render(<Products me={{ user_id: "u", tenant_id: "t", role }} />);
}

async function picker() {
  await screen.findByRole("option", { name: "Acme" });
  return screen.getByRole("combobox", { name: "Supplier for SKU-1" });
}

function patched(supplier_id: string | null) {
  return waitFor(() =>
    expect(mocks.api).toHaveBeenCalledWith("/products/p-1", {
      method: "PATCH",
      body: { supplier_id },
    }),
  );
}

beforeEach(() => {
  mocks.api.mockReset();
});

describe("Products supplier", () => {
  it("links a product to a supplier and offers only active ones", async () => {
    show(null);
    fireEvent.change(await picker(), { target: { value: "s-1" } });
    await patched("s-1");
    expect(screen.queryByRole("option", { name: /Oldco/ })).not.toBeInTheDocument();
  });

  it("removes the link", async () => {
    show("s-1");
    fireEvent.change(await picker(), { target: { value: "" } });
    await patched(null);
  });

  it("still shows a linked supplier that is inactive", async () => {
    show("s-2");
    expect(await picker()).toHaveValue("s-2");
    expect(screen.getByRole("option", { name: "Oldco (inactive)" })).toBeInTheDocument();
  });

  it("shows a viewer the supplier name only", async () => {
    show("s-1", "viewer");
    expect(await screen.findByRole("cell", { name: "Acme" })).toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
  });
});