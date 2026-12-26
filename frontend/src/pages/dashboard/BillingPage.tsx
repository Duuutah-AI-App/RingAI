import { useCallback, useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import axios from "axios";
import { useAppSession } from "@/context/AppSessionContext";
import {
  changeBillingPlan,
  createBillingCheckout,
  createBillingPortal,
  getInvoices,
  getRestaurant,
  getRestaurantId,
} from "@/lib/api";
import { Separator } from "@/components/ui/separator";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import {
  CreditCard,
  Check,
  Zap,
  Phone,
  Bot,
  TrendingUp,
  ExternalLink,
  AlertCircle,
  Loader2
} from "lucide-react";
import { toast } from "sonner";
import { getApiErrorMessage } from "@/lib/errors";
import type { Restaurant, Invoice } from "@/types";
import { deriveBillingState, planAction, type PlanAction } from "@/lib/billing";

const plans = [
  {
    name: "Starter",
    price: 249,
    calls: 400,
    features: [
      "400 AI calls/month ($0.40/call overage)",
      "AI pickup order taking",
      "1 AI voice (default)",
      "1 language",
      "Full menu & modifier management",
      "POS integration (Clover, Square)",
      "SMS order confirmations",
      "Full analytics dashboard",
      "Call history & transcripts",
      "Email support",
    ],
    popular: false,
  },
  {
    name: "Pro",
    price: 399,
    calls: 800,
    features: [
      "Everything in Starter, plus:",
      "800 AI calls/month ($0.35/call overage)",
      "AI delivery order handling",
      "AI table reservations",
      "AI upselling during calls",
      "Customer recognition",
      "Auto AI learning",
      "8 premium voice options",
      "Multi-language support (coming soon)",
      "Customer CRM profiles",
      "Priority support",
    ],
    popular: true,
  },
];

const formatDate = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString() : "");

const BillingPage = () => {
  const { activeRestaurant } = useAppSession();
  const [restaurant, setRestaurant] = useState<Restaurant | null>(null);
  const [loading, setLoading] = useState(true);
  const [upgrading, setUpgrading] = useState<string | null>(null);
  const [invoices, setInvoices] = useState<Invoice[]>([]);
  const [confirmPlan, setConfirmPlan] = useState<{ name: string; direction: "upgrade" | "downgrade" } | null>(null);
  const [searchParams, setSearchParams] = useSearchParams();

  const fetchRestaurant = useCallback(async () => {
    try {
      const restaurantId = activeRestaurant?.id || getRestaurantId();
      const [resR, resI] = await Promise.all([
        getRestaurant(restaurantId),
        getInvoices(restaurantId).catch(() => ({ data: { invoices: [] } })),
      ]);
      setRestaurant(resR.data);
      setInvoices(resI.data.invoices || []);
    } catch {
      toast.error("Failed to load billing info");
    } finally {
      setLoading(false);
    }
  }, [activeRestaurant]);

  useEffect(() => { fetchRestaurant(); }, [fetchRestaurant]);

  // Returning from Stripe Checkout. The webhook may land a moment after the
  // redirect, so refresh once more shortly afterwards.
  useEffect(() => {
    const result = searchParams.get("billing");
    if (result !== "success" && result !== "cancelled") return;
    if (result === "success") {
      toast.success("Thanks! Your subscription is being activated.");
    } else {
      toast("Checkout canceled — you weren't charged.");
    }
    const next = new URLSearchParams(searchParams);
    next.delete("billing");
    setSearchParams(next, { replace: true });
    if (result !== "success") return;
    const timer = window.setTimeout(() => { fetchRestaurant(); }, 3000);
    return () => window.clearTimeout(timer);
  }, [searchParams, setSearchParams, fetchRestaurant]);

  const isConflict = (err: unknown) => axios.isAxiosError(err) && err.response?.status === 409;

  const handleUpgrade = async (planName: string) => {
    setUpgrading(planName);
    try {
      const restaurantId = activeRestaurant?.id || getRestaurantId();
      const res = await createBillingCheckout({
        restaurant_id: restaurantId,
        plan: planName.toUpperCase(),
      });
      const url = res?.data?.checkout_url;
      if (!url) {
        toast.error("Billing checkout URL not available. Please configure Stripe.");
        return;
      }
      window.location.href = url;
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Failed to start checkout"));
      if (isConflict(err)) fetchRestaurant(); // our view of the subscription was stale
    } finally {
      setUpgrading(null);
    }
  };

  const changePlan = async (planName: string) => {
    setUpgrading(planName);
    try {
      const restaurantId = activeRestaurant?.id || getRestaurantId();
      const res = await changeBillingPlan({ restaurant_id: restaurantId, plan: planName.toUpperCase() });
      const result = res?.data || {};
      if (result.status === "upgraded") {
        toast.success(`You're now on the ${planName} plan.`);
      } else if (result.status === "downgrade_scheduled") {
        toast.success(`You'll switch to ${planName} on ${formatDate(result.effective_at)}.`);
      } else if (result.status === "downgrade_canceled") {
        toast.success(`Scheduled change canceled — you'll stay on ${planName}.`);
      }
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Failed to change plan"));
    } finally {
      setUpgrading(null);
      fetchRestaurant();
    }
  };

  const onPlanClick = (planName: string, action: PlanAction) => {
    if (action.kind === "checkout") return handleUpgrade(planName);
    if (action.kind !== "change") return;
    if (action.direction === "keep") return changePlan(planName);
    setConfirmPlan({ name: planName, direction: action.direction });
  };

  const manageBilling = async () => {
    try {
      const restaurantId = activeRestaurant?.id || getRestaurantId();
      const res = await createBillingPortal({ restaurant_id: restaurantId });
      const url = res?.data?.portal_url;
      if (!url) return toast.error("Billing portal not available");
      window.location.href = url;
    } catch (err) {
      toast.error(getApiErrorMessage(err, "Failed to open billing portal"));
      if (isConflict(err)) fetchRestaurant(); // billing was reset; show the plans to subscribe
    }
  };

  if (loading) {
    return (
      <div className="dash flex items-center justify-center py-12">
        <Loader2 className="w-6 h-6 animate-spin text-ink-soft" />
      </div>
    );
  }

  const billing = deriveBillingState(restaurant);
  const billingStatus = billing.status;
  const currentPlanLabel = billing.currentPlan
    ? plans.find((p) => p.name.toLowerCase() === billing.currentPlan)?.name || restaurant?.plan || "—"
    : "No plan";
  const pendingChange = billing.pendingPlan ? restaurant?.pending_plan_change : null;
  const pendingPlanLabel = plans.find((p) => p.name.toLowerCase() === billing.pendingPlan)?.name || "";
  const confirmTrial = billingStatus === "trialing";
  const trialEndsAt = restaurant?.trial_ends_at ? new Date(restaurant.trial_ends_at) : null;
  const trialDaysLeft = trialEndsAt ? Math.max(0, Math.ceil((trialEndsAt.getTime() - Date.now()) / (1000 * 60 * 60 * 24))) : 0;
  const callCount = restaurant?.monthly_call_count || 0;
  const callLimit =
    restaurant?.monthly_call_limit ||
    plans.find((p) => p.name.toLowerCase() === (restaurant?.plan || "").toLowerCase())?.calls ||
    plans[0].calls;
  const usagePercent = callLimit > 0 ? Math.min(100, (callCount / callLimit) * 100) : 0;

  const statusChip =
    billingStatus === "active" ? "b-success"
    : billingStatus === "trialing" ? "b-coral"
    : billing.paymentIssue ? "bg-red-500/10 text-red-600"
    : "b-muted";
  const statusLabel =
    billingStatus === "active" ? "Active"
    : billingStatus === "trialing" ? "Trial"
    : billingStatus === "past_due" ? "Past Due"
    : billingStatus === "unpaid" ? "Unpaid"
    : billingStatus === "incomplete" ? "Incomplete"
    : billingStatus === "paused" ? "Paused"
    : billingStatus === "canceled" ? "Canceled"
    : "Inactive";

  const usageFillBg =
    usagePercent > 80 ? "#dc3a2e"
    : usagePercent > 60 ? "linear-gradient(90deg,#F6BE5C,#F2A93B)"
    : undefined; // default = coral gradient from .fill

  return (
    <div className="dash space-y-8 max-w-6xl" data-testid="billing-page">
      {/* Current Plan Overview */}
      <div className="dash-card p-6">
        <div className="flex items-start justify-between mb-6 gap-4">
          <div>
            <h3 className="font-display font-bold text-lg flex items-center gap-2">
              <CreditCard className="w-5 h-5" />
              Current Plan
            </h3>
            <p className="text-sm text-ink-soft mt-1">
              Manage your subscription and billing
            </p>
          </div>
          <span className={`chip ${statusChip}`}>{statusLabel}</span>
        </div>

        <div className="grid sm:grid-cols-4 gap-4 mb-6">
          <div className="p-4 rounded-xl bg-gradient-to-br from-coral/10 to-coral/5 border border-coral/15">
            <div className="flex items-center gap-2 mb-2">
              <Zap className="w-4 h-4 text-coral" />
              <p className="text-xs text-ink-soft font-medium">Current Plan</p>
            </div>
            <p className="text-xl font-display font-bold" data-testid="current-plan-name">{currentPlanLabel}</p>
          </div>
          <div className="p-4 rounded-xl bg-[#FBF4EC]">
            <div className="flex items-center gap-2 mb-2">
              <Phone className="w-4 h-4 text-ink-soft" />
              <p className="text-xs text-ink-soft font-medium">Calls This Month</p>
            </div>
            <p className="text-xl font-display font-bold">{callCount} <span className="text-sm text-ink-soft font-normal">/ {callLimit}</span></p>
            <div className="track mt-2"><div className="fill" style={{ width: `${usagePercent}%`, background: usageFillBg }} /></div>
            {billingStatus === "trialing" && <p className="text-[10px] text-ink-soft mt-1">No overage during trial</p>}
          </div>
          <div className="p-4 rounded-xl bg-[#FBF4EC]">
            <div className="flex items-center gap-2 mb-2">
              <Bot className="w-4 h-4 text-ink-soft" />
              <p className="text-xs text-ink-soft font-medium">AI Containment</p>
            </div>
            <p className="text-xl font-display font-bold">{restaurant?.ai_containment_rate || 0}%</p>
          </div>
          <div className="p-4 rounded-xl bg-[#FBF4EC]">
            <div className="flex items-center gap-2 mb-2">
              <TrendingUp className="w-4 h-4 text-ink-soft" />
              <p className="text-xs text-ink-soft font-medium">Revenue via AI</p>
            </div>
            <p className="text-xl font-display font-bold">${((restaurant?.total_revenue || 0) / 100).toFixed(0)}</p>
          </div>
        </div>

        {!billing.hasSubscription && (
          <div className="flex items-center gap-3 p-4 rounded-xl bg-honey/10 border border-honey/25 mb-6" data-testid="billing-banner-none">
            <AlertCircle className="w-5 h-5 text-[#a26d0d] flex-shrink-0" />
            <div className="flex-1">
              {billingStatus === "canceled" ? (
                <>
                  <p className="text-sm font-medium">Your subscription has ended</p>
                  <p className="text-xs text-ink-soft">Choose a plan below to resubscribe. Billing starts right away.</p>
                </>
              ) : (
                <>
                  <p className="text-sm font-medium">No active subscription</p>
                  <p className="text-xs text-ink-soft">Choose a plan below to start using Duuutah AI</p>
                </>
              )}
            </div>
          </div>
        )}

        {billing.paymentIssue && (
          <div className="flex items-center gap-3 p-4 rounded-xl bg-red-500/10 border border-red-500/25 mb-6 flex-wrap" data-testid="billing-banner-payment">
            <AlertCircle className="w-5 h-5 text-red-600 flex-shrink-0" />
            <div className="flex-1 min-w-[12rem]">
              <p className="text-sm font-medium">
                {billingStatus === "paused" ? "Your subscription is paused" : "We couldn't collect your last payment"}
              </p>
              <p className="text-xs text-ink-soft">
                Update your payment method in Manage Subscription to keep your AI phone agent running. Plan changes are available once billing is back in good standing.
              </p>
            </div>
            <button
              onClick={manageBilling}
              className="bg-coral hover:bg-coral-deep text-white px-4 py-2 rounded-xl text-sm font-semibold transition"
              data-testid="update-payment-btn"
            >
              Update payment method
            </button>
          </div>
        )}

        {pendingChange && (
          <div className="flex items-center gap-3 p-4 rounded-xl bg-[#FBF4EC] border border-line mb-6 flex-wrap" data-testid="billing-banner-pending">
            <AlertCircle className="w-5 h-5 text-ink-soft flex-shrink-0" />
            <div className="flex-1 min-w-[12rem]">
              <p className="text-sm font-medium">
                Switching to {pendingPlanLabel} on {formatDate(pendingChange.effective_at)}
              </p>
              <p className="text-xs text-ink-soft">
                You keep {currentPlanLabel} features until then.
              </p>
            </div>
            <button
              onClick={() => changePlan(currentPlanLabel)}
              disabled={upgrading !== null}
              className="border border-line bg-[#FFFDF9] hover:border-ink/25 px-4 py-2 rounded-xl text-sm font-semibold transition disabled:opacity-50"
              data-testid="keep-plan-btn"
            >
              Keep {currentPlanLabel}
            </button>
          </div>
        )}

        <button
          onClick={manageBilling}
          className="inline-flex items-center gap-2 border border-line bg-[#FFFDF9] hover:border-ink/25 px-4 py-2 rounded-xl text-sm font-semibold transition"
          data-testid="manage-subscription-btn"
        >
          <ExternalLink className="w-4 h-4" />
          Manage Subscription
        </button>
      </div>

      {/* Pricing Plans */}
      <div>
        <h3 className="font-display font-bold text-lg mb-4">Available Plans</h3>
        <div className="grid md:grid-cols-2 gap-6 max-w-3xl">
          {plans.map((plan) => {
            const action = planAction(plan.name, billing);
            return (
            <div
              key={plan.name}
              className={`dash-card p-6 relative ${plan.popular ? "ring-2 ring-coral/40 shadow-[0_24px_60px_-32px_rgba(232,80,46,0.45)]" : ""}`}
              data-testid={`plan-card-${plan.name.toLowerCase()}`}
            >
              {plan.popular && (
                <div className="absolute -top-3 left-1/2 -translate-x-1/2">
                  <span className="bg-coral text-white text-xs font-bold px-3 py-1 rounded-full">Most Popular</span>
                </div>
              )}

              <div className="text-center mb-6">
                <h4 className="font-display font-bold text-xl mb-2">{plan.name}</h4>
                <div className="flex items-baseline justify-center gap-1">
                  <span className="text-4xl font-display font-bold">${plan.price}</span>
                  <span className="text-ink-soft">/month</span>
                </div>
                <p className="text-sm text-ink-soft mt-2">{plan.calls} calls included</p>
              </div>

              <Separator className="my-6" />

              <ul className="space-y-3 mb-6">
                {plan.features.map((feature, i) => (
                  <li key={i} className="flex items-start gap-2 text-sm">
                    <Check className="w-4 h-4 text-coral mt-0.5 flex-shrink-0" />
                    <span>{feature}</span>
                  </li>
                ))}
              </ul>

              <button
                className={`w-full rounded-xl px-4 py-2.5 text-sm font-semibold transition disabled:opacity-50 inline-flex items-center justify-center ${
                  plan.popular
                    ? "bg-coral hover:bg-coral-deep text-white"
                    : "border border-line bg-[#FFFDF9] hover:border-ink/25"
                }`}
                onClick={() => onPlanClick(plan.name, action)}
                disabled={upgrading !== null || action.kind === "disabled"}
                data-testid={`upgrade-${plan.name.toLowerCase()}-btn`}
              >
                {upgrading === plan.name ? (
                  <>
                    <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                    Processing...
                  </>
                ) : (
                  action.label
                )}
              </button>
            </div>
            );
          })}
        </div>
      </div>

      <AlertDialog open={confirmPlan !== null} onOpenChange={(open) => { if (!open) setConfirmPlan(null); }}>
        <AlertDialogContent data-testid="change-plan-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>
              {confirmPlan?.direction === "upgrade" ? `Upgrade to ${confirmPlan?.name}?` : `Switch to ${confirmPlan?.name}?`}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {confirmPlan?.direction === "upgrade"
                ? confirmTrial
                  ? `${confirmPlan?.name} features start now. Your free trial still ends on ${formatDate(restaurant?.trial_ends_at)}, and you'll be billed the ${confirmPlan?.name} price after that.`
                  : `${confirmPlan?.name} features start now. You'll be charged the prorated difference for the rest of this billing period today.`
                : `You'll keep ${currentPlanLabel} until the end of your current billing period, then move to ${confirmPlan?.name}. You won't be charged anything now.`}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              data-testid="confirm-change-plan-btn"
              onClick={() => {
                const target = confirmPlan;
                setConfirmPlan(null);
                if (target) changePlan(target.name);
              }}
            >
              {confirmPlan?.direction === "upgrade" ? "Upgrade" : "Schedule switch"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Trial Status */}
      {billingStatus === "trialing" && trialEndsAt && (
        <div className="dash-card p-6 border-coral/20" style={{ background: "rgba(232,80,46,0.04)" }}>
          <div className="flex items-center justify-between gap-4 flex-wrap">
            <div>
              <h3 className="font-display font-bold text-lg flex items-center gap-2">
                <Zap className="w-5 h-5 text-coral" />
                Free Trial Active
              </h3>
              <p className="text-sm text-ink-soft mt-1">
                {trialDaysLeft} day{trialDaysLeft !== 1 ? "s" : ""} remaining — your card will be charged on {trialEndsAt.toLocaleDateString()}
              </p>
            </div>
            <button onClick={manageBilling} className="border border-line bg-[#FFFDF9] hover:border-ink/25 px-4 py-2 rounded-xl text-sm font-semibold transition">
              Cancel Trial
            </button>
          </div>
        </div>
      )}

      {/* Invoice History */}
      {invoices.length > 0 && (
        <div className="dash-card p-6">
          <h3 className="font-display font-bold text-lg mb-4">Invoice History</h3>
          <div className="space-y-3">
            {invoices.map((inv) => (
              <div key={inv.id} className="flex items-center justify-between py-2 border-b border-line last:border-0">
                <div>
                  <p className="text-sm font-medium">{new Date(inv.date * 1000).toLocaleDateString()}</p>
                  <p className="text-xs text-ink-soft">{inv.description || "Subscription"}</p>
                </div>
                <div className="flex items-center gap-3">
                  <span className={`chip ${inv.status === "paid" ? "b-success" : inv.status === "open" ? "b-honey" : "bg-red-500/10 text-red-600"}`}>
                    {inv.status === "paid" ? "Paid" : inv.status === "open" ? "Open" : "Failed"}
                  </span>
                  <span className="text-sm font-medium">${(inv.amount / 100).toFixed(2)}</span>
                  {inv.pdf && (
                    <a href={inv.pdf} target="_blank" rel="noopener noreferrer" className="text-xs text-coral hover:underline">PDF</a>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* FAQ */}
      <div className="dash-card p-6">
        <h3 className="font-display font-bold text-lg mb-4">Billing FAQ</h3>
        <div className="space-y-4">
          <div>
            <p className="font-medium text-sm">What happens if I exceed my call limit?</p>
            <p className="text-sm text-ink-soft mt-1">
              You'll be notified when approaching your limit. Overage calls are billed at $0.40/call (Starter) or $0.35/call (Pro).
            </p>
          </div>
          <Separator />
          <div>
            <p className="font-medium text-sm">Can I change plans anytime?</p>
            <p className="text-sm text-ink-soft mt-1">
              Yes! Upgrades take effect immediately. Downgrades apply at the next billing cycle.
            </p>
          </div>
          <Separator />
          <div>
            <p className="font-medium text-sm">Do you offer refunds?</p>
            <p className="text-sm text-ink-soft mt-1">
              Cancel within 7 days for free. After 7 days, we charge the current month's fee.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};

export default BillingPage;
