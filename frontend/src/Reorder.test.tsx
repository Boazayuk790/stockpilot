import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Reorder from "./Reorder";

const mocks = vi.hoisted(() => ({ api: vi.fn() }));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, api: mocks.api };
});

const ITEM = {
  product_id: "p-1",
  sku: "SKU-1",
  name: "Widget",
  on_hand: 16,
  incoming: 0,
  daily_forecast: 0.8,
  counted_days: 5,
  lead_time_days: 30,
  days_of_cover: 20,
  status: "reorder",
  reason: null,
  suggested_quantity: 16,
  target_stock: 32,
};

function page(items: object[], total = items.length) {
  return { as_of: "2026-12-23", window_days: 28, review_days: 7, buffer_days: 3, items, total, limit: 20, offset: 0 };
}

async function cells() {
  const row = await screen.findByRole("row", { name: /SKU-1/ });
  return within(row)
    .getAllByRole("cell")
    .map((c) => c.textContent);
}

beforeEach(() => {
  mocks.api.mockReset();
});

describe("Reorder", () => {
  it("shows the quantity to order and every figure behind it", async () => {
    mocks.api.mockResolvedValue(page([ITEM]));
    render(<Reorder />);
    expect(await cells()).toEqual([
      "Widget (SKU-1)",
      "16",
      "0",
      "0.80",
      "5 of 28",
      "30",
      "20.0",
      "32",
      "Order 16",
    ]);
  });

  it.each([
    ["no_supplier", "No active supplier"],
    ["no_lead_time", "Supplier has no lead time"],
    ["no_forecast", "Not enough history to forecast"],
    ["no_demand", "No recent demand"],
  ])("explains %s in plain words", async (reason, words) => {
    const item = { ...ITEM, status: "no_suggestion", reason, suggested_quantity: null };
    mocks.api.mockResolvedValue(page([item]));
    render(<Reorder />);
    expect((await cells())[8]).toBe(words);
  });

  it("says when no order is needed", async () => {
    mocks.api.mockResolvedValue(page([{ ...ITEM, status: "ok", suggested_quantity: null }]));
    render(<Reorder />);
    expect((await cells())[8]).toBe("No order needed");
  });

  it("never shows a missing forecast as zero", async () => {
    const item = {
      ...ITEM,
      daily_forecast: null,
      counted_days: 0,
      lead_time_days: null,
      days_of_cover: null,
      target_stock: null,
      status: "no_suggestion",
      reason: "no_forecast",
      suggested_quantity: null,
    };
    mocks.api.mockResolvedValue(page([item]));
    render(<Reorder />);
    expect((await cells()).slice(3, 7)).toEqual(["No forecast", "0 of 28", "Not set", "Unknown"]);
    expect((await cells())[7]).toBe("Unknown");
  });

  it("explains what the target covers", async () => {
    mocks.api.mockResolvedValue(page([ITEM]));
    render(<Reorder />);
    expect(
      await screen.findByText(/7 days until your next check and 3 buffer days/),
    ).toBeInTheDocument();
  });

  it("reports a failed load", async () => {
    mocks.api.mockRejectedValue(new TypeError("network down"));
    render(<Reorder />);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Could not load reorder suggestions.",
    );
  });

  it("says when there are no products", async () => {
    mocks.api.mockResolvedValue(page([]));
    render(<Reorder />);
    expect(await screen.findByText("No active products.")).toBeInTheDocument();
  });

  it("asks for the next page", async () => {
    mocks.api.mockResolvedValue(page([ITEM], 45));
    render(<Reorder />);
    fireEvent.click(await screen.findByRole("button", { name: "Next" }));
    expect(mocks.api).toHaveBeenLastCalledWith("/reorder-suggestions?limit=20&offset=20");
  });
});
