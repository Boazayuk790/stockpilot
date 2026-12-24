import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { Role } from "./api";
import Suppliers from "./Suppliers";

const mocks = vi.hoisted(() => ({ api: vi.fn() }));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, api: mocks.api };
});

const ACME = { id: "s-1", name: "Acme", contact_email: null, lead_time_days: 7, is_active: true };
const LEAD = "Lead time in days for Acme";

function show(role: Role = "manager") {
  render(<Suppliers me={{ user_id: "u", tenant_id: "t", role }} />);
}

beforeEach(() => {
  mocks.api.mockReset();
  mocks.api.mockResolvedValue([ACME]);
});

describe("Suppliers", () => {
  it("lists suppliers with their lead time", async () => {
    show();
    expect(await screen.findByLabelText(LEAD)).toHaveValue(7);
    expect(screen.getByRole("cell", { name: "Acme" })).toBeInTheDocument();
  });

  it.each([
    ["5", 5],
    ["", null],
  ])("adds a supplier with lead time %j", async (typed, sent) => {
    show();
    fireEvent.change(screen.getByPlaceholderText("Supplier name"), { target: { value: "Beta" } });
    fireEvent.change(screen.getByLabelText("Lead time in days"), { target: { value: typed } });
    fireEvent.click(screen.getByRole("button", { name: "Add supplier" }));
    await waitFor(() =>
      expect(mocks.api).toHaveBeenCalledWith("/suppliers", {
        method: "POST",
        body: { name: "Beta", contact_email: null, lead_time_days: sent },
      }),
    );
  });

  it.each([
    ["14", 14],
    ["", null],
  ])("saves a changed lead time %j", async (typed, sent) => {
    show();
    const box = await screen.findByLabelText(LEAD);
    fireEvent.change(box, { target: { value: typed } });
    fireEvent.blur(box);
    await waitFor(() =>
      expect(mocks.api).toHaveBeenCalledWith("/suppliers/s-1", {
        method: "PATCH",
        body: { lead_time_days: sent },
      }),
    );
  });

  it.each(["400", "1.5"])("refuses a lead time of %s without calling the API", async (typed) => {
    show();
    const box = await screen.findByLabelText(LEAD);
    fireEvent.change(box, { target: { value: typed } });
    fireEvent.blur(box);
    expect(await screen.findByRole("alert")).toHaveTextContent("whole number from 0 to 365");
    expect(mocks.api.mock.calls.every((call) => call.length === 1)).toBe(true);
    expect(screen.getByLabelText(LEAD)).toHaveValue(7);
  });

  it("deactivates a supplier", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Deactivate" }));
    await waitFor(() =>
      expect(mocks.api).toHaveBeenCalledWith("/suppliers/s-1", {
        method: "PATCH",
        body: { is_active: false },
      }),
    );
  });

  it("gives a viewer no controls", async () => {
    show("viewer");
    expect(await screen.findByRole("cell", { name: "7" })).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(LEAD)).not.toBeInTheDocument();
  });

  it("reports a failed load", async () => {
    mocks.api.mockRejectedValue(new TypeError("network down"));
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load suppliers.");
  });
});