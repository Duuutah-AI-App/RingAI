import { describe, it, expect, beforeEach, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { renderWithProviders } from "@/test/utils/render";
import { server } from "@/test/utils/msw-server";
import { AppSessionProvider } from "@/context/AppSessionContext";
import BillingPage from "@/pages/dashboard/BillingPage";
import type { Restaurant } from "@/types";
import { toast } from "sonner";

vi.mock("sonner", () => {
  const toast = Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() });
  return { toast };
});

function Shell() {
  return (
    <AppSessionProvider>
      <BillingPage />
    </AppSessionProvider>
  );
}

function mockRestaurant(fields: Partial<Restaurant>) {
  server.use(
    http.get("*/api/restaurants/:id", ({ params }) =>
      HttpResponse.json({ id: params.id, name: "Test Restaurant A", business_type: "restaurant", ...fields })
    )
  );
}

function recordPosts(path: string, response: object = {}, status = 200) {
  const bodies: unknown[] = [];
  server.use(
    http.post(`*/api${path}`, async ({ request }) => {
      bodies.push(await request.json());
      return HttpResponse.json(response, { status });
    })
  );
  return bodies;
}

const button = (plan: string) => screen.getByTestId(`upgrade-${plan}-btn`);

async function renderPage(fields: Partial<Restaurant>) {
  mockRestaurant(fields);
  renderWithProviders(<Shell />, { initialEntries: ["/dashboard/billing"] });
  await screen.findByTestId("billing-page");
}

describe("BillingPage", () => {
  beforeEach(() => {
    localStorage.setItem("ringai.activeRestaurantId", "tenant_a_restaurant");
    vi.mocked(toast.error).mockClear();
  });

  it("shows the Starter and Pro plan options", async () => {
    renderWithProviders(<Shell />);
    await waitFor(() => {
      expect(screen.getAllByText(/Starter/i).length).toBeGreaterThan(0);
      expect(screen.getAllByText(/^Pro$/i).length).toBeGreaterThan(0);
    });
  });

  it("new customer (default STARTER, no subscription): both plans start checkout", async () => {
    const checkouts = recordPosts("/billing/create-checkout-session", { checkout_url: "" });
    await renderPage({ plan: "STARTER", billing_status: undefined });

    expect(screen.getByTestId("billing-banner-none")).toHaveTextContent(/No active subscription/);
    expect(screen.getByTestId("current-plan-name")).toHaveTextContent("No plan");
    expect(button("starter")).toBeEnabled();
    expect(button("starter")).toHaveTextContent("Get Started");

    await userEvent.click(button("starter"));
    await waitFor(() => expect(checkouts).toEqual([{ restaurant_id: "tenant_a_restaurant", plan: "STARTER" }]));
  });

  it("canceled customer can resubscribe to the plan they had", async () => {
    await renderPage({ plan: "PRO", billing_status: "canceled" });

    expect(screen.getByTestId("billing-banner-none")).toHaveTextContent(/subscription has ended/);
    expect(button("pro")).toBeEnabled();
    expect(button("pro")).toHaveTextContent("Resubscribe");
  });

  it("active Starter customer upgrades in place after confirming (no checkout)", async () => {
    const checkouts = recordPosts("/billing/create-checkout-session", { checkout_url: "x" });
    const changes = recordPosts("/billing/change-plan", { status: "upgraded", plan: "PRO" });
    await renderPage({ plan: "STARTER", billing_status: "active" });

    expect(screen.queryByTestId("billing-banner-none")).not.toBeInTheDocument();
    expect(button("starter")).toBeDisabled();
    expect(button("starter")).toHaveTextContent("Current Plan");
    expect(button("pro")).toHaveTextContent("Upgrade to Pro");

    await userEvent.click(button("pro"));
    const dialog = await screen.findByTestId("change-plan-dialog");
    expect(dialog).toHaveTextContent(/prorated difference/);
    await userEvent.click(within(dialog).getByTestId("confirm-change-plan-btn"));

    await waitFor(() => expect(changes).toEqual([{ restaurant_id: "tenant_a_restaurant", plan: "PRO" }]));
    expect(checkouts).toEqual([]);
  });

  it("trialing customer upgrade keeps the trial end date", async () => {
    await renderPage({ plan: "STARTER", billing_status: "trialing", trial_ends_at: "2030-01-15T12:00:00Z" });

    await userEvent.click(button("pro"));
    const dialog = await screen.findByTestId("change-plan-dialog");
    expect(dialog).toHaveTextContent(/trial still ends on/);
    expect(dialog).toHaveTextContent(new Date("2030-01-15T12:00:00Z").toLocaleDateString());
  });

  it("downgrade is confirmed as end-of-period and cancel sends nothing", async () => {
    const changes = recordPosts("/billing/change-plan", { status: "downgrade_scheduled" });
    await renderPage({ plan: "PRO", billing_status: "active" });

    expect(button("starter")).toHaveTextContent("Switch to Starter");
    await userEvent.click(button("starter"));
    const dialog = await screen.findByTestId("change-plan-dialog");
    expect(dialog).toHaveTextContent(/end of your current billing period/);
    await userEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));

    await waitFor(() => expect(screen.queryByTestId("change-plan-dialog")).not.toBeInTheDocument());
    expect(changes).toEqual([]);
  });

  it("pending downgrade shows a banner with Keep action", async () => {
    const changes = recordPosts("/billing/change-plan", { status: "downgrade_canceled", plan: "PRO" });
    await renderPage({
      plan: "PRO",
      billing_status: "active",
      pending_plan_change: { plan: "STARTER", effective_at: "2030-02-01T00:00:00Z" },
    });

    const banner = screen.getByTestId("billing-banner-pending");
    expect(banner).toHaveTextContent(/Switching to Starter on/);
    expect(button("starter")).toBeDisabled();
    expect(button("starter")).toHaveTextContent("Scheduled");

    await userEvent.click(screen.getByTestId("keep-plan-btn"));
    await waitFor(() => expect(changes).toEqual([{ restaurant_id: "tenant_a_restaurant", plan: "PRO" }]));
  });

  it.each(["past_due", "unpaid", "incomplete", "paused"])("%s: payment banner, plan buttons disabled", async (status) => {
    const portal = recordPosts("/billing/portal", { portal_url: "" });
    await renderPage({ plan: "PRO", billing_status: status });

    expect(screen.getByTestId("billing-banner-payment")).toBeInTheDocument();
    expect(screen.queryByTestId("billing-banner-none")).not.toBeInTheDocument();
    expect(button("pro")).toBeDisabled();
    expect(button("starter")).toBeDisabled();

    await userEvent.click(screen.getByTestId("update-payment-btn"));
    await waitFor(() => expect(portal).toHaveLength(1));
  });

  it("shows the server's message when checkout is refused", async () => {
    recordPosts(
      "/billing/create-checkout-session",
      { detail: "You already have a subscription. Use Switch plan to change it — a new subscription won't be created." },
      409
    );
    await renderPage({ plan: "STARTER", billing_status: "inactive" });

    await userEvent.click(button("pro"));
    await waitFor(() =>
      expect(toast.error).toHaveBeenCalledWith(expect.stringMatching(/You already have a subscription/))
    );
  });

  it("returning from Stripe Checkout shows the outcome", async () => {
    mockRestaurant({ plan: "STARTER", billing_status: "inactive" });
    renderWithProviders(<Shell />, { initialEntries: ["/dashboard/billing?billing=cancelled"] });
    await screen.findByTestId("billing-page");
    await waitFor(() => expect(toast).toHaveBeenCalledWith(expect.stringMatching(/weren't charged/)));
  });

  it("stale Active record: after the server corrects it, the page offers Resubscribe", async () => {
    let status = "active";
    server.use(
      http.get("*/api/restaurants/:id", ({ params }) =>
        HttpResponse.json({ id: params.id, business_type: "restaurant", plan: "STARTER", billing_status: status })
      ),
      http.post("*/api/billing/change-plan", () => {
        status = "canceled"; // the backend synced the record from Stripe
        return HttpResponse.json(
          { detail: "Your previous subscription has ended. Choose a plan to start a new one." },
          { status: 409, headers: { "X-Billing-Code": "subscription_ended" } }
        );
      })
    );
    renderWithProviders(<Shell />, { initialEntries: ["/dashboard/billing"] });
    await screen.findByTestId("billing-page");

    await userEvent.click(button("pro"));
    await userEvent.click(within(await screen.findByTestId("change-plan-dialog")).getByTestId("confirm-change-plan-btn"));

    await waitFor(() => expect(button("pro")).toHaveTextContent("Resubscribe"));
    expect(button("starter")).toHaveTextContent("Resubscribe");
    expect(screen.getByTestId("billing-banner-none")).toHaveTextContent(/subscription has ended/);
    expect(toast.error).toHaveBeenCalledWith(expect.stringMatching(/previous subscription has ended/));
  });
});
