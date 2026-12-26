"""A stored Stripe customer that doesn't exist in this Stripe account ("No such
customer") must not leave the owner stuck: checkout starts over with a fresh
customer, change-plan and the portal say billing needs setting up again, and the
old ID is kept for follow-up. Other Stripe errors still fail closed.

All Stripe calls go through ``stripe_sdk_mock``; nothing reaches the network.
"""

from __future__ import annotations

import pytest
import stripe

from tests._constants import TENANT_A_ID

pytestmark = pytest.mark.integration

AUTH_A = {"Authorization": "Bearer tenant_a"}


def _missing(*_a, **_kw):
    raise stripe.InvalidRequestError("No such customer: 'cus_gone'", param="customer", code="resource_missing")


def _down(*_a, **_kw):
    raise stripe.APIConnectionError("network down")


async def _set(db, **fields):
    await db.restaurants.update_one({"id": TENANT_A_ID}, {"$set": fields})


async def _rest(db):
    return await db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})


STALE = dict(
    stripe_customer_id="cus_gone",
    stripe_subscription_id="sub_gone",
    billing_status="active",
    plan="STARTER",
    subscription_started_at="2026-09-21T00:00:00+00:00",
)


def test_missing_customer_detection():
    from server import _is_missing_customer

    assert _is_missing_customer(stripe.InvalidRequestError("No such customer: 'cus_x'", param="customer", code="resource_missing"))
    assert _is_missing_customer(stripe.InvalidRequestError("No such customer: 'cus_x'", param=None))
    assert not _is_missing_customer(stripe.InvalidRequestError("No such price: 'price_x'", param="price", code="resource_missing"))
    assert not _is_missing_customer(stripe.APIConnectionError("down"))
    assert not _is_missing_customer(ValueError("No such customer"))


async def test_checkout_starts_over_with_a_fresh_customer(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set(patched_server_db, **STALE)
    monkeypatch.setattr(stripe.Subscription, "list", _missing)

    r = client.post("/api/billing/create-checkout-session", headers=AUTH_A,
                    json={"restaurant_id": TENANT_A_ID, "plan": "pro"})

    assert r.status_code == 200, r.text
    assert len(stripe_sdk_mock["customer_create"]) == 1
    assert stripe_sdk_mock["checkout_create"][0]["customer"] == "cus_test_123"
    # A returning customer gets no second free trial.
    assert "trial_period_days" not in stripe_sdk_mock["checkout_create"][0]["subscription_data"]
    rest = await _rest(patched_server_db)
    assert rest["stripe_customer_id"] == "cus_test_123"
    assert rest["stripe_missing_customer_ids"] == ["cus_gone"]
    assert "stripe_subscription_id" not in rest
    assert rest["billing_status"] == "pending"


async def test_checkout_still_fails_closed_when_stripe_is_down(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set(patched_server_db, **STALE)
    monkeypatch.setattr(stripe.Subscription, "list", _down)

    r = client.post("/api/billing/create-checkout-session", headers=AUTH_A,
                    json={"restaurant_id": TENANT_A_ID, "plan": "pro"})

    assert r.status_code == 502
    assert stripe_sdk_mock["customer_create"] == []
    assert stripe_sdk_mock["checkout_create"] == []
    assert (await _rest(patched_server_db))["stripe_customer_id"] == "cus_gone"


async def test_change_plan_resets_billing_with_a_clear_message(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set(patched_server_db, **STALE)
    monkeypatch.setattr(stripe.Subscription, "list", _missing)

    r = client.post("/api/billing/change-plan", headers=AUTH_A,
                    json={"restaurant_id": TENANT_A_ID, "plan": "PRO"})

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "billing_reset"
    assert "set up again" in r.json()["detail"]
    rest = await _rest(patched_server_db)
    assert "stripe_customer_id" not in rest
    assert rest["billing_status"] == "none"
    assert rest["subscription_started_at"] == STALE["subscription_started_at"]
    assert stripe_sdk_mock["subscription_modify"] == []


async def test_portal_resets_billing_with_a_clear_message(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set(patched_server_db, **STALE)
    monkeypatch.setattr(stripe.billing_portal.Session, "create", _missing)

    r = client.post("/api/billing/portal", headers=AUTH_A, json={"restaurant_id": TENANT_A_ID})

    assert r.status_code == 409
    assert r.headers["X-Billing-Code"] == "billing_reset"
    assert "stripe_customer_id" not in await _rest(patched_server_db)


async def test_portal_other_error_is_a_clear_502_not_a_crash(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set(patched_server_db, **STALE)
    monkeypatch.setattr(stripe.billing_portal.Session, "create", _down)

    r = client.post("/api/billing/portal", headers=AUTH_A, json={"restaurant_id": TENANT_A_ID})

    assert r.status_code == 502
    assert "Manage Subscription" in r.json()["detail"]
    assert (await _rest(patched_server_db))["stripe_customer_id"] == "cus_gone"


async def test_invoices_for_a_missing_customer_are_empty(
    client, two_tenant_with_memberships, stripe_sdk_mock, patched_server_db, monkeypatch
):
    await _set(patched_server_db, **STALE)
    monkeypatch.setattr(stripe.Invoice, "list", _missing)

    r = client.get(f"/api/billing/invoices?restaurant_id={TENANT_A_ID}", headers=AUTH_A)

    assert r.status_code == 200
    assert r.json() == {"invoices": []}
