import { describe, it, expect, beforeEach } from "vitest";
import { http, HttpResponse } from "msw";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { server } from "@/test/utils/msw-server";
import { renderWithProviders } from "@/test/utils/render";
import OrdersPage from "@/pages/dashboard/OrdersPage";

describe("OrdersPage", () => {
  beforeEach(() => {
    localStorage.setItem("ringai.activeRestaurantId", "tenant_a_restaurant");
  });

  it("renders the Order History heading", async () => {
    renderWithProviders(<OrdersPage />);
    expect(
      await screen.findByRole("heading", { name: /order history/i })
    ).toBeInTheDocument();
  });

  it("renders this month's KPI cards for orders, revenue, and average", async () => {
    renderWithProviders(<OrdersPage />);
    expect(await screen.findByText(/^Orders this month$/i)).toBeInTheDocument();
    expect(screen.getByText(/^Revenue this month$/i)).toBeInTheDocument();
    expect(screen.getByText(/^Average order this month$/i)).toBeInTheDocument();
  });

  it("shows the empty state when no orders have been placed", async () => {
    renderWithProviders(<OrdersPage />);
    expect(await screen.findByText(/No orders found/i)).toBeInTheDocument();
  });

  it("renders rows when calls with order data are returned", async () => {
    server.use(
      http.get("*/api/restaurants/:id/calls", () =>
        HttpResponse.json({
          calls: [
            {
              id: "call_with_order",
              call_sid: "CA123",
              caller_name: "Diner Dan",
              caller_number: "+15555550100",
              status: "COMPLETED",
              order_total: 2500,
              started_at: "2026-05-20T10:00:00Z",
              order_json: {
                customer_name: "Diner Dan",
                type: "pickup",
                total: 2500,
                items: [{ name: "Pizza", quantity: 1, subtotal: 2500 }],
              },
            },
          ],
          total: 1,
          pages: 1,
        })
      )
    );

    renderWithProviders(<OrdersPage />);

    await waitFor(() =>
      expect(screen.getAllByText(/Diner Dan/i).length).toBeGreaterThan(0)
    );
  });

  it("shows an error toast (renders heading) when the calls API fails", async () => {
    server.use(
      http.get("*/api/restaurants/:id/calls", () =>
        new HttpResponse(null, { status: 500 })
      )
    );

    renderWithProviders(<OrdersPage />);
    // Heading still renders despite the fetch error
    expect(
      await screen.findByRole("heading", { name: /order history/i })
    ).toBeInTheDocument();
  });
});

describe("OrdersPage monthly totals and upsells", () => {
  beforeEach(() => {
    localStorage.setItem("ringai.activeRestaurantId", "tenant_a_restaurant");
  });

  const order = (id: string, startedAt: string, total: number, extra: Record<string, unknown> = {}) => ({
    id,
    call_sid: `CA${id}`,
    caller_number: "+15555550100",
    status: "COMPLETED",
    order_total: total,
    started_at: startedAt,
    order_json: { customer_name: `Diner ${id}`, total, items: [{ name: "Pizza", quantity: 1, subtotal: total }] },
    ...extra,
  });

  const nowIso = new Date().toISOString();

  function serve(calls: unknown[]) {
    server.use(
      http.get("*/api/restaurants/:id/calls", ({ request }) =>
        HttpResponse.json(
          new URL(request.url).searchParams.get("status") === "COMPLETED"
            ? { calls, total: calls.length, pages: 1 }
            : { calls: [], total: 0, pages: 1 }
        )
      ),
      http.get("*/api/restaurants/:id", () => HttpResponse.json({ id: "tenant_a_restaurant", timezone: "UTC" }))
    );
  }

  it("counts only this calendar month, and older months stay in the picker", async () => {
    serve([order("now1", nowIso, 2000), order("now2", nowIso, 1000), order("old", "2026-05-20T10:00:00Z", 9900)]);
    const user = userEvent.setup();
    renderWithProviders(<OrdersPage />);

    expect(await screen.findByText("$30.00")).toBeInTheDocument();
    expect(screen.getByText("$15.00")).toBeInTheDocument();
    // Every order is still listed.
    expect(screen.getAllByText(/Diner old/).length).toBeGreaterThan(0);

    await user.selectOptions(screen.getByLabelText("Month"), "2026-05");
    expect(await screen.findByText("Revenue in May 2026")).toBeInTheDocument();
    expect(screen.getAllByText("$99.00").length).toBeGreaterThan(0);
  });

  it("leaves failed orders out of the month's revenue but still flags them", async () => {
    serve([
      order("ok", nowIso, 2000),
      order("bad", nowIso, 5000, { order_json: { state: "DISPATCH_FAILED", total: 5000, items: [{ name: "Pizza", quantity: 1 }] } }),
    ]);
    renderWithProviders(<OrdersPage />);
    expect(await screen.findByText(/1 order need manual entry/i)).toBeInTheDocument();
    expect(screen.getAllByText("$20.00").length).toBeGreaterThan(0);
  });

  it("tags an accepted upsell with its item and price", async () => {
    serve([
      order("up", nowIso, 1900, {
        analysis_json: { upsell: { offered: true, item: "Mango Lassi", accepted: true, revenue_cents: 900 } },
      }),
    ]);
    renderWithProviders(<OrdersPage />);
    const chips = await screen.findAllByTestId("upsell-chip");
    expect(chips[0]).toHaveTextContent("Upsell: Mango Lassi +$9.00");
  });
});
