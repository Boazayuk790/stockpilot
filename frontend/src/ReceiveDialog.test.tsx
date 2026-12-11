import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import ReceiveDialog, { type ReceiveLine } from "./ReceiveDialog";

const mocks = vi.hoisted(() => ({
  api: vi.fn(),
  newKey: vi.fn(),
  locations: [{ id: "loc-1", name: "Main", is_default: true, is_active: true }],
}));

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, api: mocks.api };
});
vi.mock("./hooks", () => ({
  useApi: () => ({ data: mocks.locations, failed: false }),
}));
vi.mock("./inventory-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./inventory-api")>();
  return { ...actual, newKey: mocks.newKey };
});

// SKU-A has 8 outstanding. SKU-B is fully received, so it must not appear.
const LINES: ReceiveLine[] = [
  { product_id: "p-a", sku: "SKU-A", name: "Widget", quantity: 10, received_quantity: 2 },
  { product_id: "p-b", sku: "SKU-B", name: "Gadget", quantity: 5, received_quantity: 5 },
];
const PATH = "/purchase-orders/po-1/receive";

function setup() {
  const onDone = vi.fn();
  render(<ReceiveDialog orderId="po-1" lines={LINES} onClose={vi.fn()} onDone={onDone} />);
  return { onDone };
}

function setQuantity(value: string) {
  fireEvent.change(screen.getByLabelText("Quantity to receive for SKU-A"), {
    target: { value },
  });
}

function submit() {
  const form = screen.getByRole("dialog").querySelector("form");
  if (!form) throw new Error("form not found");
  fireEvent.submit(form);
}

beforeEach(() => {
  let n = 0;
  mocks.api.mockReset();
  mocks.api.mockResolvedValue(null);
  mocks.newKey.mockReset();
  mocks.newKey.mockImplementation(() => `key-${++n}`);
});

describe("ReceiveDialog validation", () => {
  it("lists only lines that still have outstanding quantity", () => {
    setup();
    expect(screen.getByLabelText("Quantity to receive for SKU-A")).toHaveValue(8);
    expect(screen.queryByLabelText("Quantity to receive for SKU-B")).not.toBeInTheDocument();
  });

  it("rejects a quantity above the outstanding amount without calling the API", () => {
    setup();
    setQuantity("9");
    submit();
    expect(screen.getByRole("alert")).toHaveTextContent("SKU-A: enter a whole number from 0 to 8.");
    expect(mocks.api).not.toHaveBeenCalled();
  });

  it("rejects a submission where every line is zero", () => {
    setup();
    setQuantity("0");
    submit();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Enter a quantity above zero for at least one line.",
    );
    expect(mocks.api).not.toHaveBeenCalled();
  });
});

describe("ReceiveDialog submit and idempotency", () => {
  it("sends the outstanding quantity, location and an idempotency key", async () => {
    const { onDone } = setup();
    submit();
    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(mocks.api).toHaveBeenCalledWith(PATH, {
      method: "POST",
      body: { location_id: "loc-1", lines: [{ product_id: "p-a", quantity: 8 }] },
      headers: { "Idempotency-Key": "key-1" },
    });
  });

  it("reuses the same key when an identical payload is retried after a network failure", async () => {
    mocks.api.mockRejectedValueOnce(new TypeError("network down"));
    setup();
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Network problem");
    submit();
    await waitFor(() => expect(mocks.api).toHaveBeenCalledTimes(2));
    const sent = expect.objectContaining({ headers: { "Idempotency-Key": "key-1" } });
    expect(mocks.api).toHaveBeenNthCalledWith(1, PATH, sent);
    expect(mocks.api).toHaveBeenNthCalledWith(2, PATH, sent);
  });

  it("uses a new key when the quantity changes between attempts", async () => {
    mocks.api.mockRejectedValueOnce(new TypeError("network down"));
    setup();
    submit();
    await screen.findByRole("alert");
    setQuantity("3");
    submit();
    await waitFor(() => expect(mocks.api).toHaveBeenCalledTimes(2));
    expect(mocks.api).toHaveBeenNthCalledWith(
      2,
      PATH,
      expect.objectContaining({
        body: { location_id: "loc-1", lines: [{ product_id: "p-a", quantity: 3 }] },
        headers: { "Idempotency-Key": "key-2" },
      }),
    );
  });

  it("shows the SKU instead of the product id in server error messages", async () => {
    mocks.api.mockRejectedValueOnce(new ApiError(409, { detail: "Product p-a over-received" }));
    setup();
    submit();
    expect(await screen.findByRole("alert")).toHaveTextContent("Product SKU-A over-received");
  });
});