// Billing state shown on the Billing page, derived from the restaurant record
// that the Stripe webhooks keep in sync. Pure helpers so they can be tested.
import type { Restaurant } from "@/types";

// Mirrors the backend: every Stripe status in which a subscription still exists.
const LIVE_STATUSES = new Set(["trialing", "active", "past_due", "unpaid", "incomplete", "paused"]);
const PAYMENT_ISSUE_STATUSES = new Set(["past_due", "unpaid", "incomplete", "paused"]);
const PLAN_RANK: Record<string, number> = { starter: 1, pro: 2 };

export type PlanAction =
  | { kind: "checkout"; label: string }
  | { kind: "change"; label: string; direction: "upgrade" | "downgrade" | "keep" }
  | { kind: "disabled"; label: string };

export interface BillingState {
  status: string;
  hasSubscription: boolean;
  paymentIssue: boolean;
  currentPlan: string | null; // lower-case plan name, only while subscribed
  pendingPlan: string | null; // lower-case plan of a scheduled downgrade
}

export function deriveBillingState(restaurant: Restaurant | null): BillingState {
  const status = (restaurant?.billing_status || "inactive").toLowerCase();
  const hasSubscription = LIVE_STATUSES.has(status);
  return {
    status,
    hasSubscription,
    paymentIssue: PAYMENT_ISSUE_STATUSES.has(status),
    currentPlan: hasSubscription && restaurant?.plan ? restaurant.plan.toLowerCase() : null,
    pendingPlan: hasSubscription && restaurant?.pending_plan_change?.plan
      ? restaurant.pending_plan_change.plan.toLowerCase()
      : null,
  };
}

/** What a plan card's button does for a customer in the given billing state. */
export function planAction(planName: string, state: BillingState): PlanAction {
  const plan = planName.toLowerCase();
  if (!state.hasSubscription) {
    return { kind: "checkout", label: state.status === "canceled" ? "Resubscribe" : "Get Started" };
  }
  if (state.paymentIssue) {
    return { kind: "disabled", label: plan === state.currentPlan ? "Current Plan" : "Update payment to switch" };
  }
  if (plan === state.currentPlan) {
    return state.pendingPlan
      ? { kind: "change", label: `Keep ${planName}`, direction: "keep" }
      : { kind: "disabled", label: "Current Plan" };
  }
  if (plan === state.pendingPlan) {
    return { kind: "disabled", label: "Scheduled" };
  }
  const upgrade = (PLAN_RANK[plan] || 0) > (PLAN_RANK[state.currentPlan || ""] || 0);
  return upgrade
    ? { kind: "change", label: `Upgrade to ${planName}`, direction: "upgrade" }
    : { kind: "change", label: `Switch to ${planName}`, direction: "downgrade" };
}
