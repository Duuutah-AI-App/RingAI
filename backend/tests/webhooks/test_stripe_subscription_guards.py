"""Stripe webhooks must only change billing state for the restaurant's own subscription.

A customer can end up with more than one subscription (an old canceled one, or a
duplicate created before the checkout guard existed). Events from a subscription
other than the restaurant's live one must not overwrite its status, plan or trial.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from tests._constants import TENANT_A_ID

pytestmark = [pytest.mark.webhook, pytest.mark.integration]

TRIAL_END = 1_790_000_000
_counter = {"n": 0}


def _post(client, event_type: str, obj: dict):
    _counter["n"] += 1
    body = json.dumps({"id": f"evt_guard_{_counter['n']}", "type": event_type, "data": {"object": obj}}).encode()
    r = client.post(
        "/api/webhooks/stripe",
        content=body,
        headers={"Stripe-Signature": "t=0,v1=ignored-by-mock", "Content-Type": "application/json"},
    )
    assert r.status_code == 200, r.text
    return r


def _subscription(sub_id, status="active", price="price_pro_test", **extra):
    return {
        "id": sub_id,
        "customer": "cus_a",
        "status": status,
        "items": {"data": [{"price": {"id": price}}]},
        **extra,
    }


async def _seed(db, **fields):
    await db.restaurants.insert_one({
        "id": TENANT_A_ID,
        "name": "Tenant A",
        "business_type": "restaurant",
        "stripe_customer_id": "cus_a",
        **fields,
    })


async def _rest(db):
    return await db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})


LIVE = {"stripe_subscription_id": "sub_main", "billing_status": "active", "plan": "PRO"}


# ---------------------------------------------------------------------------
# Events from another subscription of the same customer
# ---------------------------------------------------------------------------


async def test_update_from_other_subscription_is_ignored(client, patched_server_db, stripe_sdk_mock):
    await _seed(patched_server_db, **LIVE)

    _post(client, "customer.subscription.updated", _subscription("sub_dup", status="past_due", price="price_starter_test"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_main"
    assert rest["billing_status"] == "active"
    assert rest["plan"] == "PRO"


async def test_deleting_a_duplicate_does_not_cancel_the_restaurant(
    client, patched_server_db, stripe_sdk_mock, monkeypatch
):
    import server

    notices = []

    async def _notice(customer_id, reason):
        notices.append((customer_id, reason))

    monkeypatch.setattr(server, "_notify_service_suspended", _notice)
    await _seed(patched_server_db, **LIVE)

    _post(client, "customer.subscription.deleted", _subscription("sub_dup", status="canceled"))

    assert (await _rest(patched_server_db))["billing_status"] == "active"
    assert notices == []


async def test_deleting_the_restaurants_own_subscription_cancels_it(
    client, patched_server_db, stripe_sdk_mock, monkeypatch
):
    import server

    async def _notice(customer_id, reason):
        return None

    monkeypatch.setattr(server, "_notify_service_suspended", _notice)
    await _seed(
        patched_server_db, **LIVE,
        pending_plan_change={"plan": "STARTER", "effective_at": "2026-12-31T00:00:00+00:00"},
    )

    _post(client, "customer.subscription.deleted", _subscription("sub_main", status="canceled"))

    rest = await _rest(patched_server_db)
    assert rest["billing_status"] == "canceled"
    assert "pending_plan_change" not in rest


async def test_failed_invoice_of_other_subscription_is_ignored(client, patched_server_db, stripe_sdk_mock):
    await _seed(patched_server_db, **LIVE)

    _post(client, "invoice.payment_failed", {"customer": "cus_a", "subscription": "sub_dup"})

    assert (await _rest(patched_server_db))["billing_status"] == "active"


async def test_failed_invoice_new_api_shape_is_matched_by_parent_subscription(
    client, patched_server_db, stripe_sdk_mock
):
    """2025+ API versions moved invoice.subscription to parent.subscription_details."""
    await _seed(patched_server_db, **LIVE)

    _post(client, "invoice.payment_failed", {
        "customer": "cus_a",
        "parent": {"type": "subscription_details", "subscription_details": {"subscription": "sub_dup"}},
    })
    assert (await _rest(patched_server_db))["billing_status"] == "active"

    _post(client, "invoice.payment_failed", {
        "customer": "cus_a",
        "parent": {"type": "subscription_details", "subscription_details": {"subscription": "sub_main"}},
    })
    assert (await _rest(patched_server_db))["billing_status"] == "past_due"


async def test_new_subscription_is_adopted_after_old_one_ended(client, patched_server_db, stripe_sdk_mock):
    """A returning customer: the stored subscription is dead, so the new one counts."""
    await _seed(patched_server_db, stripe_subscription_id="sub_old", billing_status="canceled", plan="PRO")

    _post(client, "customer.subscription.created", _subscription("sub_new", status="active", price="price_starter_test"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_new"
    assert rest["billing_status"] == "active"
    assert rest["plan"] == "STARTER"


# ---------------------------------------------------------------------------
# Trials and invoices
# ---------------------------------------------------------------------------


async def test_trial_start_invoice_does_not_end_the_trial(client, patched_server_db, stripe_sdk_mock):
    await _seed(patched_server_db, stripe_subscription_id="sub_main", billing_status="trialing", monthly_call_count=4)

    _post(client, "invoice.paid", {"customer": "cus_a", "subscription": "sub_main", "amount_paid": 0})

    rest = await _rest(patched_server_db)
    assert rest["billing_status"] == "trialing"
    assert rest["monthly_call_count"] == 0


@pytest.mark.parametrize("status", ["past_due", "unpaid", "incomplete"])
async def test_paid_invoice_recovers_payment_issue(client, patched_server_db, stripe_sdk_mock, status):
    await _seed(patched_server_db, stripe_subscription_id="sub_main", billing_status=status)

    _post(client, "invoice.payment_succeeded", {"customer": "cus_a", "subscription": "sub_main"})

    assert (await _rest(patched_server_db))["billing_status"] == "active"


async def test_trialing_update_records_stripe_trial_end(client, patched_server_db, stripe_sdk_mock):
    await _seed(patched_server_db, stripe_subscription_id="sub_main", billing_status="trialing", plan="STARTER")

    _post(client, "customer.subscription.updated",
          _subscription("sub_main", status="trialing", price="price_pro_test", trial_end=TRIAL_END))

    rest = await _rest(patched_server_db)
    assert rest["plan"] == "PRO"
    assert rest["trial_ends_at"] == datetime.fromtimestamp(TRIAL_END, tz=timezone.utc).isoformat()


async def test_scheduled_downgrade_taking_effect_clears_pending_change(client, patched_server_db, stripe_sdk_mock):
    await _seed(
        patched_server_db, **LIVE,
        pending_plan_change={"plan": "STARTER", "effective_at": "2026-12-31T00:00:00+00:00"},
    )

    # Unrelated update while still on Pro keeps the pending change.
    _post(client, "customer.subscription.updated", _subscription("sub_main", price="price_pro_test"))
    assert (await _rest(patched_server_db))["pending_plan_change"]["plan"] == "STARTER"

    # The schedule's phase change moves the subscription to Starter.
    _post(client, "customer.subscription.updated", _subscription("sub_main", price="price_starter_test"))
    rest = await _rest(patched_server_db)
    assert rest["plan"] == "STARTER"
    assert "pending_plan_change" not in rest


# ---------------------------------------------------------------------------
# Ordering between checkout.session.completed and customer.subscription.*
# ---------------------------------------------------------------------------


def _checkout_completed(sub_id, plan="PRO", trial="1"):
    return {
        "mode": "subscription",
        "customer": "cus_a",
        "subscription": sub_id,
        "metadata": {"restaurant_id": TENANT_A_ID, "plan": plan, "trial": trial},
    }


async def test_subscription_event_before_checkout_completed(client, patched_server_db, stripe_sdk_mock):
    """subscription.created arrives first with the real trial end; the later
    checkout.session.completed must not reset status, plan or trial."""
    await _seed(patched_server_db, billing_status="pending")

    _post(client, "customer.subscription.created",
          _subscription("sub_main", status="trialing", price="price_pro_test", trial_end=TRIAL_END))
    _post(client, "checkout.session.completed", _checkout_completed("sub_main", plan="STARTER"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_main"
    assert rest["billing_status"] == "trialing"
    assert rest["plan"] == "PRO"
    assert rest["trial_ends_at"] == datetime.fromtimestamp(TRIAL_END, tz=timezone.utc).isoformat()
    assert rest["is_active"] is True
    assert rest["onboarding_step"] == 7
    assert rest["subscription_started_at"]


async def test_checkout_without_trial_starts_active(client, patched_server_db, stripe_sdk_mock):
    await _seed(patched_server_db, stripe_subscription_id="sub_old", billing_status="canceled",
                trial_ends_at="2026-01-01T00:00:00+00:00")

    _post(client, "checkout.session.completed", _checkout_completed("sub_new", trial="0"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_new"
    assert rest["billing_status"] == "active"
    assert "trial_ends_at" not in rest


async def test_duplicate_checkout_completion_is_flagged_not_applied(client, patched_server_db, stripe_sdk_mock):
    await _seed(patched_server_db, **LIVE)

    _post(client, "checkout.session.completed", _checkout_completed("sub_dup", plan="STARTER"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_main"
    assert rest["billing_status"] == "active"
    assert rest["plan"] == "PRO"
    assert rest["stripe_duplicate_subscription_ids"] == ["sub_dup"]
    assert stripe_sdk_mock["subscription_retrieve"] == ["sub_main"]


async def test_checkout_replaces_stale_stored_subscription(client, patched_server_db, stripe_sdk_mock):
    """DB still says active (a deletion webhook was missed) but Stripe says the
    stored subscription is canceled: the new checkout is the real subscription."""
    await _seed(patched_server_db, **LIVE)
    stripe_sdk_mock["subscription_statuses"] = {"sub_main": "canceled"}

    _post(client, "checkout.session.completed", _checkout_completed("sub_new", plan="STARTER", trial="0"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_new"
    assert rest["billing_status"] == "active"
    assert rest["plan"] == "STARTER"
    assert "stripe_duplicate_subscription_ids" not in rest


async def test_checkout_flags_duplicate_when_stripe_cannot_be_checked(
    client, patched_server_db, stripe_sdk_mock, monkeypatch
):
    import stripe

    def _boom(sub_id, **kw):
        raise stripe.APIConnectionError("down")

    monkeypatch.setattr(stripe.Subscription, "retrieve", _boom, raising=False)
    await _seed(patched_server_db, **LIVE)

    _post(client, "checkout.session.completed", _checkout_completed("sub_dup"))

    rest = await _rest(patched_server_db)
    assert rest["stripe_subscription_id"] == "sub_main"
    assert rest["stripe_duplicate_subscription_ids"] == ["sub_dup"]
