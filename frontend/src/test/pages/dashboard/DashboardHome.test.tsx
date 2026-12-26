import { describe, it, expect, beforeEach } from "vitest";
import { http, HttpResponse } from "msw";
import { screen, waitFor } from "@testing-library/react";
import { server } from "@/test/utils/msw-server";
import { renderWithProviders } from "@/test/utils/render";
import { AppSessionProvider } from "@/context/AppSessionContext";
import DashboardHome from "@/pages/dashboard/DashboardHome";
import { SAMPLE_ANALYTICS_SUMMARY } from "@/test/utils/fixtures";

function Shell() {
  return (
    <AppSessionProvider>
      <DashboardHome />
    </AppSessionProvider>
  );
}

describe("DashboardHome page (Duuutah AI overview)", () => {
  beforeEach(() => {
    localStorage.setItem("ringai.activeRestaurantId", "tenant_a_restaurant");
  });

  it("renders the daily-briefing hero and weekly/monthly toggle", async () => {
    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/your daily briefing/i)).toBeInTheDocument()
    );
    expect(screen.getByRole("button", { name: /weekly/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /monthly/i })).toBeInTheDocument();
  });

  it("shows the empty-state briefing and 'all clear' when there are no calls", async () => {
    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/no calls yet this week/i)).toBeInTheDocument()
    );
    expect(screen.getByText(/all clear/i)).toBeInTheDocument();
  });

  it("renders KPI stat cards when analytics return real numbers", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        HttpResponse.json(SAMPLE_ANALYTICS_SUMMARY)
      )
    );

    renderWithProviders(<Shell />);
    await waitFor(() => {
      // "Revenue" is also the chart legend label, so match all
      expect(screen.getAllByText(/Revenue/i).length).toBeGreaterThan(0);
      expect(screen.getByText(/Quality/i)).toBeInTheDocument();
      // "handled by AI" also appears in the hero chip, so match all
      expect(screen.getAllByText(/Handled by AI/i).length).toBeGreaterThan(0);
      expect(screen.getByText(/Escalated/i)).toBeInTheDocument();
    });
  });

  it("summarizes call volume and escalations in the briefing", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        HttpResponse.json(SAMPLE_ANALYTICS_SUMMARY)
      )
    );

    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/Duuutah answered 18 calls this week/i)).toBeInTheDocument()
    );
    // 4 escalated calls surface in the "Needs you" section
    expect(
      screen.getByText(/needed a human this week/i)
    ).toBeInTheDocument();
  });

  it("labels all-time figures instead of presenting them as this period's (older backend)", async () => {
    const {
      avg_quality_this_week, avg_quality_this_month,
      ai_containment_rate_this_week, ai_containment_rate_this_month,
      escalated_this_week, escalated_this_month,
      ...legacy
    } = SAMPLE_ANALYTICS_SUMMARY;
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () => HttpResponse.json(legacy))
    );

    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/Duuutah answered 18 calls this week/i)).toBeInTheDocument()
    );
    expect(screen.queryByText(/a human hand-off/i)).not.toBeInTheDocument();
    expect(screen.getByText(/4 calls needed a human in total/i)).toBeInTheDocument();
    expect(screen.getByText(/Quality · all time/i)).toBeInTheDocument();
    expect(screen.getByText(/Escalated · all time/i)).toBeInTheDocument();
  });

  it("uses the selected period's escalations, not the all-time count", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        HttpResponse.json({ ...SAMPLE_ANALYTICS_SUMMARY, escalated_calls: 9, escalated_this_week: 1 })
      )
    );

    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/1 call needed a human hand-off/i)).toBeInTheDocument()
    );
    expect(screen.getByText(/1 call needed a human this week/i)).toBeInTheDocument();
    expect(screen.queryByText(/all time/i, { selector: "p" })).not.toBeInTheDocument();
  });

  it("renders top items when present in the analytics payload", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        HttpResponse.json(SAMPLE_ANALYTICS_SUMMARY)
      )
    );

    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/Margherita Pizza/i)).toBeInTheDocument()
    );
  });

  it("renders 'No order data yet' when top_items is empty", async () => {
    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(screen.getByText(/No order data yet/i)).toBeInTheDocument()
    );
  });

  it("recovers (renders the layout) when the analytics request fails", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        new HttpResponse(null, { status: 500 })
      )
    );

    renderWithProviders(<Shell />);
    // Briefing hero still renders; toast error is fired internally
    await waitFor(() =>
      expect(screen.getByText(/your daily briefing/i)).toBeInTheDocument()
    );
  });

  it("offers a CSV export button", async () => {
    renderWithProviders(<Shell />);
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: /export/i })
      ).toBeInTheDocument()
    );
  });
});

describe("DashboardHome upsell card", () => {
  beforeEach(() => {
    localStorage.setItem("ringai.activeRestaurantId", "tenant_a_restaurant");
  });

  it("shows this month's upsell revenue and acceptance on Pro", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        HttpResponse.json({
          ...SAMPLE_ANALYTICS_SUMMARY,
          upsell_enabled: true,
          upsell_month: "2026-12",
          upsell_offered_this_month: 40,
          upsell_accepted_this_month: 12,
          upsell_revenue_this_month: 8400,
          upsell_top_items: [{ name: "Mango Lassi", count: 7, revenue_cents: 3150 }],
        })
      )
    );
    renderWithProviders(<Shell />);
    expect(await screen.findByTestId("upsell-revenue")).toHaveTextContent("$84.00");
    expect(screen.getByText(/AI upselling · December 2026/)).toBeInTheDocument();
    expect(screen.getByText(/Suggestions accepted \(30%\)/)).toBeInTheDocument();
    expect(screen.getByText("$31.50")).toBeInTheDocument();
  });

  it("explains upselling is a Pro feature on Starter", async () => {
    server.use(
      http.get("*/api/restaurants/:id/analytics/summary", () =>
        HttpResponse.json({ ...SAMPLE_ANALYTICS_SUMMARY, upsell_enabled: false })
      )
    );
    renderWithProviders(<Shell />);
    expect(await screen.findByText(/AI upselling is a Pro feature/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /upgrade/i })).toHaveAttribute("href", "/dashboard/billing");
  });

  it("explains how the quality score is worked out", async () => {
    renderWithProviders(<Shell />);
    const label = await screen.findByText(/^Quality/);
    expect(label).toHaveAttribute("title", expect.stringContaining("order accuracy 35"));
  });
});
