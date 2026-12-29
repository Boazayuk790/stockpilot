import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import Alerts from "./Alerts";
import type { Role } from "./api";

const mocks = vi.hoisted(() => ({ api: vi.fn() }));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, api: mocks.api };
});

const LOW = {
  id: "a-1",
  sku: "SKU-1",
  product_name: "Widget",
  kind: "low_stock",
  status: "open",
  on_hand: 5,
  reorder_point: 15,
  incoming: null,
  daily_forecast: null,
  lead_time_days: null,
  opened_at: "2026-12-29T10:00:00Z",
};
const RUN_OUT = {
  ...LOW,
  id: "a-2",
  kind: "run_out_risk",
  on_hand: 16,
  reorder_point: null,
  incoming: 0,
  daily_forecast: 0.8,
  lead_time_days: 30,
};

function show(rows: object[], role: Role = "staff") {
  mocks.api.mockImplementation((path: string) =>
    Promise.resolve({ items: path.includes("status=open") ? rows : [] }),
  );
  render(<Alerts me={{ user_id: "u", tenant_id: "t", role }} />);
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

describe("Alerts", () => {
  it("explains a low-stock alert", async () => {
    show([LOW]);
    expect((await cells()).slice(1, 4)).toEqual(["Low stock", "5", "At or below reorder point 15"]);
  });

  it("explains a run-out warning with its figures", async () => {
    show([RUN_OUT]);
    expect((await cells()).slice(1, 4)).toEqual([
      "May run out",
      "16",
      "0 incoming, 0.80 sold a day, 30-day lead time",
    ]);
  });

  it("acknowledges a run-out warning", async () => {
    show([RUN_OUT]);
    fireEvent.click(await screen.findByRole("button", { name: "Acknowledge" }));
    await waitFor(() =>
      expect(mocks.api).toHaveBeenCalledWith("/alerts/a-2/acknowledge", { method: "POST" }),
    );
  });

  it("gives a viewer no acknowledge button", async () => {
    show([RUN_OUT], "viewer");
    await cells();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("says when there are no alerts", async () => {
    show([]);
    expect(await screen.findByText("No active alerts.")).toBeInTheDocument();
  });
});
