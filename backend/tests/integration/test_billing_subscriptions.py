"""Subscription safety: duplicate prevention at checkout and in-place plan changes.

Covers:
  POST /api/billing/create-checkout-session  (duplicate guard, trial eligibility,
                                              server-side price, locking, URLs)
  POST /api/billing/change-plan              (upgrade / downgrade / cancel downgrade)
  POST /api/billing/portal                   (return URL)

All Stripe calls go through ``stripe_sdk_mock``; nothing reaches the network.
Prices come from pyproject's test env: STARTER=price_starter_test, PRO=price_pro_test.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone

import pytest
import stripe

from tests._constants import TENANT_A_ID

pytestmark = pytest.mark.integration

AUTH_A = {"Authorization": "Bearer tenant_a"}
AUTH_B = {"Authorization": "Bearer tenant_b"}
STARTER = "price_starter_test"
PRO = "price_pro_test"
PERIOD_START = 1_780_000_000
PERIOD_END = PERIOD_START + 30 * 86400


def _sub(sub_id="sub_1", status="active", price=STARTER, **extra):
    return {
        "id": sub_id,
        "status": status,
        "items": {"data": [{"id": f"si_{sub_id}", "price": {"id": price}, "quantity": 1}]},
        **extra,
    }


async def _set_restaurant(db, **fields):
    await db.restaurants.update_one({"id": TENANT_A_ID}, {"$set": fields})


async def _restaurant(db):
    return await db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})


def _checkout(client, plan="pro", **extra):
    return client.post(
        "/api/billing/create-checkout-session",
        headers=AUTH_A,
        json={"restaurant_id": TENANT_A_ID, "plan": plan, **extra},
    )


def _change(client, plan, headers=AUTH_A):
    return client.post(
        "/api/billing/change-plan",
        headers=headers,
        json={"restaurant_id": TENANT_A_ID, "plan": plan},
    )


# ---------------------------------------------------------------------------
# Checkout: duplicate prevention
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["trialing", "active"])
async def test_checkout_blocked_when_live_subscription_on_other_plan(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, status
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["subscriptions"].append(_sub(status=status, price=STARTER))

    r = _checkout(client, plan="pro")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "use_plan_change"
    assert stripe_sdk_mock["checkout_create"] == []
    assert stripe_sdk_mock["subscription_list"][0]["customer"] == "cus_a"
    assert stripe_sdk_mock["subscription_list"][0]["status"] == "all"


async def test_checkout_blocked_when_already_on_requested_plan(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=PRO))

    r = _checkout(client, plan="pro")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "already_subscribed"
    assert stripe_sdk_mock["checkout_create"] == []


@pytest.mark.parametrize("status", ["past_due", "unpaid", "incomplete", "paused"])
async def test_checkout_blocked_for_payment_issue_statuses(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, status
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["subscriptions"].append(_sub(status=status))

    r = _checkout(client, plan="starter")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "payment_issue"
    assert stripe_sdk_mock["checkout_create"] == []


async def test_checkout_finds_live_subscription_on_a_later_page(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    """The first page only has canceled subscriptions; the live one is on page 2.
    The guard must iterate every page (auto_paging_iter), not just ``.data``."""
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    page_one = [_sub(f"sub_old_{i}", status="canceled") for i in range(100)]
    page_two = [_sub("sub_live", status="active")]

    class _Page(dict):
        data = page_one

        def auto_paging_iter(self):
            return iter(page_one + page_two)

    monkeypatch.setattr(stripe.Subscription, "list", lambda **kw: _Page(), raising=False)

    r = _checkout(client, plan="pro")

    assert r.status_code == 409
    assert stripe_sdk_mock["checkout_create"] == []


async def test_checkout_fails_closed_when_stripe_is_unreachable(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")

    def _boom(**kw):
        raise stripe.APIConnectionError("network down")

    monkeypatch.setattr(stripe.Subscription, "list", _boom, raising=False)

    r = _checkout(client, plan="pro")

    assert r.status_code == 502
    assert stripe_sdk_mock["checkout_create"] == []
    # The lock is released so the customer can retry.
    assert "billing_lock_until" not in await _restaurant(patched_server_db)


async def test_checkout_fails_closed_when_open_sessions_cannot_be_expired(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["open_checkout_sessions"].append({"id": "cs_old"})

    def _boom(session_id, **kw):
        raise stripe.APIError("boom")

    monkeypatch.setattr(stripe.checkout.Session, "expire", _boom, raising=False)

    r = _checkout(client, plan="pro")

    assert r.status_code == 502
    assert stripe_sdk_mock["checkout_create"] == []


async def test_checkout_expires_earlier_open_sessions(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["open_checkout_sessions"].extend([{"id": "cs_old_1"}, {"id": "cs_old_2"}])

    r = _checkout(client, plan="pro")

    assert r.status_code == 200
    assert stripe_sdk_mock["checkout_session_list"][0] == {"customer": "cus_a", "status": "open", "limit": 100}
    assert stripe_sdk_mock["checkout_session_expire"] == ["cs_old_1", "cs_old_2"]
    assert len(stripe_sdk_mock["checkout_create"]) == 1


async def test_checkout_refused_while_another_billing_request_holds_the_lock(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    future = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
    await _set_restaurant(patched_server_db, billing_lock_until=future)

    r = _checkout(client, plan="pro")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "billing_in_progress"
    assert stripe_sdk_mock["customer_create"] == []
    assert stripe_sdk_mock["checkout_create"] == []
    # Someone else's lock is left alone.
    assert (await _restaurant(patched_server_db))["billing_lock_until"] == future


async def test_checkout_proceeds_when_previous_lock_expired(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    past = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    await _set_restaurant(patched_server_db, billing_lock_until=past)

    r = _checkout(client, plan="pro")

    assert r.status_code == 200
    assert "billing_lock_until" not in await _restaurant(patched_server_db)


async def test_concurrent_checkouts_create_only_one_session(
    async_client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, mock_clerk, monkeypatch
):
    """Two simultaneous clicks: one gets a checkout URL, the other a 409."""
    original_create = stripe.checkout.Session.create

    def _slow_create(**kw):
        time.sleep(0.3)  # runs in a worker thread; holds the request open
        return original_create(**kw)

    monkeypatch.setattr(stripe.checkout.Session, "create", _slow_create, raising=False)
    body = {"restaurant_id": TENANT_A_ID, "plan": "pro"}

    r1, r2 = await asyncio.gather(
        async_client.post("/api/billing/create-checkout-session", headers=AUTH_A, json=body),
        async_client.post("/api/billing/create-checkout-session", headers=AUTH_A, json=body),
    )

    assert sorted([r1.status_code, r2.status_code]) == [200, 409]
    assert len(stripe_sdk_mock["checkout_create"]) == 1
    assert len(stripe_sdk_mock["customer_create"]) == 1


# ---------------------------------------------------------------------------
# Checkout: price, trial and return URLs
# ---------------------------------------------------------------------------


async def test_checkout_ignores_client_supplied_price_id(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    r = _checkout(client, plan="starter", price_id="price_attacker_cheap")

    assert r.status_code == 200
    session = stripe_sdk_mock["checkout_create"][0]
    assert session["line_items"] == [{"price": STARTER, "quantity": 1}]


async def test_first_subscription_gets_trial_and_billing_return_urls(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    r = _checkout(client, plan="pro")

    assert r.status_code == 200
    session = stripe_sdk_mock["checkout_create"][0]
    assert session["mode"] == "subscription"
    assert session["line_items"] == [{"price": PRO, "quantity": 1}]
    assert session["subscription_data"]["trial_period_days"] == 7
    assert session["subscription_data"]["metadata"] == {"restaurant_id": TENANT_A_ID, "plan": "PRO"}
    assert session["metadata"]["trial"] == "1"
    assert session["success_url"].endswith("/dashboard/billing?billing=success")
    assert session["cancel_url"].endswith("/dashboard/billing?billing=cancelled")
    rest = await _restaurant(patched_server_db)
    assert rest["stripe_customer_id"] == "cus_test_123"
    assert "billing_lock_until" not in rest


async def test_onboarding_checkout_keeps_onboarding_return_urls(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    r = _checkout(client, plan="starter", source="onboarding")

    assert r.status_code == 200
    session = stripe_sdk_mock["checkout_create"][0]
    assert session["success_url"].endswith("/dashboard?billing=success")
    assert session["cancel_url"].endswith("/onboarding?billing=cancelled")


@pytest.mark.parametrize("old_status", ["canceled", "incomplete_expired"])
async def test_returning_customer_trial_eligibility(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, old_status
):
    """A canceled subscription used up the trial; an incomplete_expired one
    (checkout never paid) did not."""
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["subscriptions"].append(_sub(status=old_status))

    r = _checkout(client, plan="pro")

    assert r.status_code == 200
    session = stripe_sdk_mock["checkout_create"][0]
    if old_status == "canceled":
        assert "trial_period_days" not in session["subscription_data"]
        assert session["metadata"]["trial"] == "0"
    else:
        assert session["subscription_data"]["trial_period_days"] == 7
        assert session["metadata"]["trial"] == "1"


async def test_no_trial_when_db_records_an_earlier_subscription(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    """Covers a customer whose Stripe history is gone (e.g. a new customer id)."""
    await _set_restaurant(patched_server_db, subscription_started_at="2026-01-01T00:00:00+00:00")

    r = _checkout(client, plan="pro")

    assert r.status_code == 200
    assert "trial_period_days" not in stripe_sdk_mock["checkout_create"][0]["subscription_data"]


async def test_portal_returns_to_billing_page(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")

    r = client.post("/api/billing/portal", headers=AUTH_A, json={"restaurant_id": TENANT_A_ID})

    assert r.status_code == 200
    assert stripe_sdk_mock["portal_create"][0]["return_url"].endswith("/dashboard/billing")


# ---------------------------------------------------------------------------
# Change plan
# ---------------------------------------------------------------------------


async def test_upgrade_active_subscription_is_immediate_and_prorated(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="STARTER")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=STARTER))

    r = _change(client, "pro")

    assert r.status_code == 200
    assert r.json() == {"status": "upgraded", "plan": "PRO"}
    assert stripe_sdk_mock["subscription_modify"] == [{
        "id": "sub_1",
        "items": [{"id": "si_sub_1", "price": PRO}],
        "proration_behavior": "always_invoice",
        "payment_behavior": "pending_if_incomplete",
    }]
    assert stripe_sdk_mock["checkout_create"] == []
    rest = await _restaurant(patched_server_db)
    assert rest["plan"] == "PRO"
    assert "billing_lock_until" not in rest


async def test_upgrade_during_trial_keeps_trial_end_and_does_not_charge(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="STARTER", billing_status="trialing")
    stripe_sdk_mock["subscriptions"].append(_sub(status="trialing", price=STARTER, trial_end=PERIOD_END))

    r = _change(client, "pro")

    assert r.status_code == 200
    modify = stripe_sdk_mock["subscription_modify"][0]
    assert modify["trial_end"] == PERIOD_END
    assert modify["proration_behavior"] == "none"
    assert "payment_behavior" not in modify
    assert (await _restaurant(patched_server_db))["billing_status"] == "trialing"


async def test_upgrade_with_failed_payment_does_not_change_plan(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="STARTER")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=STARTER))
    monkeypatch.setattr(
        stripe.Subscription, "modify",
        lambda sub_id, **kw: {"id": sub_id, "pending_update": {"expires_at": PERIOD_END}},
        raising=False,
    )

    r = _change(client, "pro")

    assert r.status_code == 402
    assert (await _restaurant(patched_server_db))["plan"] == "STARTER"


async def test_upgrade_releases_pending_downgrade_schedule(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    """Hypothetical 3-tier path: covers releasing a schedule before an upgrade."""
    await _set_restaurant(
        patched_server_db, stripe_customer_id="cus_a", plan="STARTER",
        pending_plan_change={"plan": "STARTER", "effective_at": "2026-12-31T00:00:00+00:00"},
    )
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=STARTER, schedule="sub_sched_1"))

    r = _change(client, "pro")

    assert r.status_code == 200
    assert stripe_sdk_mock["schedule_release"] == ["sub_sched_1"]
    assert "pending_plan_change" not in await _restaurant(patched_server_db)


async def test_downgrade_is_scheduled_for_end_of_period(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="PRO")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=PRO))
    stripe_sdk_mock["schedule_object"] = {
        "current_phase": {"start_date": PERIOD_START, "end_date": PERIOD_END},
        "phases": [{
            "start_date": PERIOD_START, "end_date": PERIOD_END, "trial_end": None,
            "items": [{"price": PRO, "quantity": 1}],
        }],
    }

    r = _change(client, "starter")

    assert r.status_code == 200
    effective = datetime.fromtimestamp(PERIOD_END, tz=timezone.utc).isoformat()
    assert r.json() == {"status": "downgrade_scheduled", "plan": "STARTER", "effective_at": effective}
    # The subscription itself is not changed now.
    assert stripe_sdk_mock["subscription_modify"] == []
    assert stripe_sdk_mock["schedule_create"] == [{"from_subscription": "sub_1"}]
    (modify,) = stripe_sdk_mock["schedule_modify"]
    assert modify["end_behavior"] == "release"
    assert modify["proration_behavior"] == "none"
    assert modify["phases"] == [
        {"items": [{"price": PRO, "quantity": 1}], "start_date": PERIOD_START, "end_date": PERIOD_END},
        {"items": [{"price": STARTER, "quantity": 1}], "duration": {"interval": "month", "interval_count": 1}},
    ]
    rest = await _restaurant(patched_server_db)
    assert rest["plan"] == "PRO"  # still Pro until the period ends
    assert rest["pending_plan_change"] == {"plan": "STARTER", "effective_at": effective}


async def test_downgrade_during_trial_keeps_trial_on_current_phase(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="PRO", billing_status="trialing")
    stripe_sdk_mock["subscriptions"].append(_sub(status="trialing", price=PRO, trial_end=PERIOD_END))
    stripe_sdk_mock["schedule_object"] = {
        "current_phase": {"start_date": PERIOD_START, "end_date": PERIOD_END},
        "phases": [{
            "start_date": PERIOD_START, "end_date": PERIOD_END, "trial_end": PERIOD_END,
            "items": [{"price": {"id": PRO}, "quantity": 1}],
        }],
    }

    r = _change(client, "starter")

    assert r.status_code == 200
    current = stripe_sdk_mock["schedule_modify"][0]["phases"][0]
    assert current["trial"] is True
    assert current["end_date"] == PERIOD_END
    assert "trial_end" not in current


async def test_downgrade_reuses_existing_schedule(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="PRO")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=PRO, schedule={"id": "sub_sched_9"}))
    stripe_sdk_mock["schedule_object"] = {
        "current_phase": {"start_date": PERIOD_START, "end_date": PERIOD_END},
        "phases": [{"start_date": PERIOD_START, "end_date": PERIOD_END, "items": [{"price": PRO, "quantity": 1}]}],
    }

    r = _change(client, "starter")

    assert r.status_code == 200
    assert stripe_sdk_mock["schedule_create"] == []
    assert stripe_sdk_mock["schedule_retrieve"] == ["sub_sched_9"]
    assert stripe_sdk_mock["schedule_modify"][0]["id"] == "sub_sched_9"


async def test_choosing_current_plan_cancels_pending_downgrade(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(
        patched_server_db, stripe_customer_id="cus_a", plan="PRO",
        pending_plan_change={"plan": "STARTER", "effective_at": "2026-12-31T00:00:00+00:00"},
    )
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=PRO, schedule="sub_sched_1"))

    r = _change(client, "pro")

    assert r.status_code == 200
    assert r.json()["status"] == "downgrade_canceled"
    assert stripe_sdk_mock["schedule_release"] == ["sub_sched_1"]
    assert "pending_plan_change" not in await _restaurant(patched_server_db)


async def test_change_to_current_plan_without_schedule_is_409(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="PRO")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=PRO))

    r = _change(client, "pro")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "already_on_plan"


@pytest.mark.parametrize(
    "customer,subs,code",
    [
        (None, [], "no_subscription"),
        ("cus_a", [], "no_subscription"),
        ("cus_a", [_sub(status="canceled")], "no_subscription"),
        ("cus_a", [_sub("sub_1"), _sub("sub_2")], "multiple_subscriptions"),
        ("cus_a", [_sub(status="past_due")], "payment_issue"),
        ("cus_a", [_sub(status="paused")], "payment_issue"),
        ("cus_a", [_sub(price="price_legacy_unknown")], "unsupported_subscription"),
    ],
)
async def test_change_plan_refusals(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, customer, subs, code
):
    if customer:
        await _set_restaurant(patched_server_db, stripe_customer_id=customer)
    stripe_sdk_mock["subscriptions"].extend(subs)

    r = _change(client, "pro")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == code
    assert stripe_sdk_mock["subscription_modify"] == []
    assert stripe_sdk_mock["schedule_modify"] == []
    assert stripe_sdk_mock["checkout_create"] == []


async def test_change_plan_stripe_failure_is_502_and_releases_lock(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", plan="STARTER")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=STARTER))

    def _boom(sub_id, **kw):
        raise stripe.APIConnectionError("network down")

    monkeypatch.setattr(stripe.Subscription, "modify", _boom, raising=False)

    r = _change(client, "pro")

    assert r.status_code == 502
    rest = await _restaurant(patched_server_db)
    assert rest.get("plan") == "STARTER"
    assert "billing_lock_until" not in rest


async def test_change_plan_invalid_plan_400(client, two_tenant_with_memberships, stripe_sdk_mock):
    assert _change(client, "enterprise").status_code == 400


async def test_change_plan_other_tenant_forbidden(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=STARTER))

    r = _change(client, "pro", headers=AUTH_B)

    assert r.status_code in (403, 404)
    assert stripe_sdk_mock["subscription_list"] == []


def test_change_plan_requires_auth(client):
    r = client.post("/api/billing/change-plan", json={"restaurant_id": TENANT_A_ID, "plan": "pro"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# Stale billing status: the record says live, Stripe says otherwise
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "subs,expected",
    [
        ([], "canceled"),
        ([_sub(status="canceled", created=100)], "canceled"),
        ([_sub("sub_a", status="canceled", created=100), _sub("sub_b", status="incomplete_expired", created=200)],
         "incomplete_expired"),
    ],
)
async def test_change_plan_corrects_stale_active_record(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, subs, expected
):
    await _set_restaurant(
        patched_server_db, stripe_customer_id="cus_a", billing_status="active", plan="STARTER",
        pending_plan_change={"plan": "STARTER", "effective_at": "2026-12-31T00:00:00+00:00"},
    )
    stripe_sdk_mock["subscriptions"].extend(subs)

    r = _change(client, "pro")

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "subscription_ended"
    assert "previous subscription has ended" in r.json()["detail"]
    rest = await _restaurant(patched_server_db)
    assert rest["billing_status"] == expected
    assert "pending_plan_change" not in rest
    assert "billing_lock_until" not in rest
    assert stripe_sdk_mock["subscription_modify"] == []
    assert stripe_sdk_mock["checkout_create"] == []


async def test_change_plan_without_live_sub_and_record_not_live_is_no_subscription(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", billing_status="canceled")
    stripe_sdk_mock["subscriptions"].append(_sub(status="canceled"))

    r = _change(client, "pro")

    assert r.headers["X-Billing-Code"] == "no_subscription"
    assert (await _restaurant(patched_server_db))["billing_status"] == "canceled"


async def test_checkout_corrects_stale_active_record_and_proceeds(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", billing_status="active")
    stripe_sdk_mock["subscriptions"].append(_sub(status="canceled"))

    r = _checkout(client, plan="pro")

    assert r.status_code == 200
    assert (await _restaurant(patched_server_db))["billing_status"] == "canceled"
    # A returning customer: no second trial.
    assert "trial_period_days" not in stripe_sdk_mock["checkout_create"][0]["subscription_data"]


async def test_live_subscription_is_never_overwritten_by_sync(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db
):
    await _set_restaurant(patched_server_db, stripe_customer_id="cus_a", billing_status="active", plan="STARTER")
    stripe_sdk_mock["subscriptions"].append(_sub(status="active", price=STARTER))

    r = _change(client, "pro")

    assert r.status_code == 200
    assert (await _restaurant(patched_server_db))["billing_status"] == "active"
