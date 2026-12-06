import { describe, it, expect } from "vitest";
import { deriveBillingState, planAction } from "@/lib/billing";

const state = (billing_status?: string, plan?: string, pending?: string) =>
  deriveBillingState({
    billing_status,
    plan,
    pending_plan_change: pending ? { plan: pending, effective_at: "2026-12-31T00:00:00Z" } : null,
  });

describe("deriveBillingState", () => {
  it.each(["trialing", "active", "past_due", "unpaid", "incomplete", "paused"])("%s counts as subscribed", (s) => {
    expect(state(s, "PRO").hasSubscription).toBe(true);
  });

  it.each([undefined, "inactive", "pending", "canceled", "incomplete_expired"])("%s has no subscription", (s) => {
    const st = state(s, "STARTER");
    expect(st.hasSubscription).toBe(false);
    // The backend defaults plan to STARTER; it must not read as the current plan.
    expect(st.currentPlan).toBeNull();
  });

  it("flags payment issues", () => {
    expect(state("past_due", "PRO").paymentIssue).toBe(true);
    expect(state("active", "PRO").paymentIssue).toBe(false);
  });
});

describe("planAction", () => {
  it("offers checkout to new customers on every plan, including the default STARTER", () => {
    expect(planAction("Starter", state("inactive", "STARTER"))).toEqual({ kind: "checkout", label: "Get Started" });
    expect(planAction("Pro", state(undefined))).toEqual({ kind: "checkout", label: "Get Started" });
  });

  it("lets canceled customers resubscribe to their old plan", () => {
    expect(planAction("Pro", state("canceled", "PRO"))).toEqual({ kind: "checkout", label: "Resubscribe" });
  });

  it.each(["active", "trialing"])("%s: upgrade, downgrade and current plan", (s) => {
    expect(planAction("Pro", state(s, "STARTER"))).toMatchObject({ kind: "change", direction: "upgrade" });
    expect(planAction("Starter", state(s, "STARTER"))).toEqual({ kind: "disabled", label: "Current Plan" });
    expect(planAction("Starter", state(s, "PRO"))).toMatchObject({ kind: "change", direction: "downgrade" });
  });

  it("never offers checkout to a subscribed customer", () => {
    for (const s of ["trialing", "active", "past_due", "unpaid", "incomplete", "paused"]) {
      for (const plan of ["Starter", "Pro"]) {
        expect(planAction(plan, state(s, "PRO")).kind).not.toBe("checkout");
      }
    }
  });

  it.each(["past_due", "unpaid", "incomplete", "paused"])("%s: all plan buttons disabled", (s) => {
    expect(planAction("Pro", state(s, "PRO")).kind).toBe("disabled");
    expect(planAction("Starter", state(s, "PRO"))).toEqual({ kind: "disabled", label: "Update payment to switch" });
  });

  it("with a pending downgrade: keep current plan, scheduled target", () => {
    const st = state("active", "PRO", "STARTER");
    expect(planAction("Pro", st)).toEqual({ kind: "change", label: "Keep Pro", direction: "keep" });
    expect(planAction("Starter", st)).toEqual({ kind: "disabled", label: "Scheduled" });
  });
});
