"""Plan call limits (Starter 400, Pro 800), moving existing subscribers at renewal,
and the dashboard's calendar-month upsell figures."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from tests._constants import TENANT_A_ID

pytestmark = pytest.mark.integration

_n = {"n": 0}


def _post(client, event_type: str, obj: dict):
    _n["n"] += 1
    body = json.dumps({"id": f"evt_limits_{_n['n']}", "type": event_type, "data": {"object": obj}}).encode()
    r = client.post(
        "/api/webhooks/stripe",
        content=body,
        headers={"Stripe-Signature": "t=0,v1=ignored-by-mock", "Content-Type": "application/json"},
    )
    assert r.status_code == 200, r.text


# --- plan limits ----------------------------------------------------------

def test_plan_limits():
    from server import get_plan_features

    assert get_plan_features("STARTER")["monthly_call_limit"] == 400
    assert get_plan_features("PRO")["monthly_call_limit"] == 800
    # Overage rates are unchanged.
    assert get_plan_features("STARTER")["overage_per_call_cents"] == 40
    assert get_plan_features("PRO")["overage_per_call_cents"] == 35


async def _seed(db, **fields):
    await db.restaurants.insert_one({
        "id": TENANT_A_ID, "name": "Tenant A", "business_type": "restaurant",
        "stripe_customer_id": "cus_lim", "stripe_subscription_id": "sub_lim",
        "billing_status": "active", **fields,
    })


async def _rest(db):
    return await db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})


@pytest.mark.parametrize("plan,old,new", [("STARTER", 500, 400), ("PRO", 1000, 800)])
async def test_renewal_moves_existing_subscriber_to_new_limit(client, patched_server_db, stripe_sdk_mock, plan, old, new):
    await _seed(patched_server_db, plan=plan, monthly_call_limit=old, monthly_call_count=321)

    _post(client, "invoice.paid", {"customer": "cus_lim", "subscription": "sub_lim", "billing_reason": "subscription_cycle"})

    rest = await _rest(patched_server_db)
    assert rest["monthly_call_limit"] == new
    assert rest["monthly_call_count"] == 0


async def test_mid_period_invoice_keeps_the_current_limit(client, patched_server_db, stripe_sdk_mock):
    """An upgrade's proration invoice is not a renewal: nobody's limit drops mid-month."""
    await _seed(patched_server_db, plan="STARTER", monthly_call_limit=500)

    _post(client, "invoice.paid", {"customer": "cus_lim", "subscription": "sub_lim", "billing_reason": "subscription_update"})

    assert (await _rest(patched_server_db))["monthly_call_limit"] == 500


async def test_overage_uses_plan_limit_when_none_is_stored(patched_server_db, stripe_sdk_mock):
    from server import _record_call_for_billing

    await _seed(patched_server_db, plan="STARTER", monthly_call_count=400)
    rest = await _rest(patched_server_db)
    await _record_call_for_billing(rest, TENANT_A_ID, "call_lim_1")
    assert len(stripe_sdk_mock["invoiceitem_create"]) == 1  # call 401 > 400


# --- upsell month stats ---------------------------------------------------

def _call(started_at, upsell, state="DISPATCHED"):
    return {"started_at": started_at, "analysis_json": {"upsell": upsell}, "order_json": {"state": state}}


ACC = lambda item, cents: {"offered": True, "item": item, "accepted": True, "revenue_cents": cents}  # noqa: E731
DEC = {"offered": True, "item": "Coke", "accepted": False, "revenue_cents": 0}


def test_upsell_stats_count_only_this_calendar_month():
    from server import _upsell_month_stats

    now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    calls = [
        _call("2026-12-02T18:00:00+00:00", ACC("Mango Lassi", 450)),
        _call("2026-12-10T18:00:00+00:00", ACC("Mango Lassi", 900)),
        _call("2026-12-11T18:00:00+00:00", ACC("Coke", 300)),
        _call("2026-12-12T18:00:00+00:00", DEC),
        _call("2026-11-30T18:00:00+00:00", ACC("Coke", 300)),           # last month
        _call("2026-12-13T18:00:00+00:00", ACC("Coke", 300), "DISPATCH_FAILED"),  # not earned
        _call("2026-12-14T18:00:00+00:00", {"offered": False}),
    ]
    s = _upsell_month_stats(calls, "UTC", now)
    assert s["upsell_month"] == "2026-12"
    assert s["upsell_offered_this_month"] == 5
    assert s["upsell_accepted_this_month"] == 3
    assert s["upsell_revenue_this_month"] == 1650
    assert s["upsell_top_items"][0] == {"name": "Mango Lassi", "count": 2, "revenue_cents": 1350}


def test_upsell_month_uses_the_restaurant_time_zone():
    """11:30 PM on Nov 30 in Chicago is already Dec 1 in UTC; it belongs to November."""
    from server import _upsell_month_stats

    calls = [_call("2026-12-01T05:30:00+00:00", ACC("Coke", 300))]
    dec_now = datetime(2026, 12, 15, tzinfo=timezone.utc)
    assert _upsell_month_stats(calls, "America/Chicago", dec_now)["upsell_revenue_this_month"] == 0
    assert _upsell_month_stats(calls, "UTC", dec_now)["upsell_revenue_this_month"] == 300
    # Starts again at zero on the 1st.
    jan_now = datetime(2027, 1, 1, 7, tzinfo=timezone.utc)
    assert _upsell_month_stats(calls, "America/Chicago", jan_now)["upsell_offered_this_month"] == 0


def test_unknown_time_zone_falls_back_to_utc():
    from server import _month_key_in_tz

    assert _month_key_in_tz("2026-12-31T23:30:00+00:00", "Not/AZone") == "2026-12"
    assert _month_key_in_tz(None, "UTC") is None
    assert _month_key_in_tz("garbage", "UTC") is None


async def test_summary_reports_upsell_for_pro(client, two_tenant_with_memberships, patched_server_db):
    await patched_server_db.restaurants.update_one({"id": TENANT_A_ID}, {"$set": {"plan": "PRO", "timezone": "UTC"}})
    now = datetime.now(timezone.utc).isoformat()
    await patched_server_db.call_records.insert_one({
        "id": "c_up", "restaurant_id": TENANT_A_ID, "call_sid": "CAUP", "started_at": now,
        "status": "COMPLETED", "order_total": 1900,
        "order_json": {"state": "DISPATCHED", "items": [{"name": "Mango Lassi", "quantity": 2, "subtotal": 900}]},
        "analysis_json": {"upsell": ACC("Mango Lassi", 900)},
    })
    body = client.get(f"/api/restaurants/{TENANT_A_ID}/analytics/summary",
                      headers={"Authorization": "Bearer tenant_a"}).json()
    assert body["upsell_enabled"] is True
    assert body["upsell_revenue_this_month"] == 900
    assert body["upsell_accepted_this_month"] == 1


async def test_summary_marks_upsell_unavailable_on_starter(client, two_tenant_with_memberships, patched_server_db):
    await patched_server_db.restaurants.update_one({"id": TENANT_A_ID}, {"$set": {"plan": "STARTER"}})
    body = client.get(f"/api/restaurants/{TENANT_A_ID}/analytics/summary",
                      headers={"Authorization": "Bearer tenant_a"}).json()
    assert body["upsell_enabled"] is False
    assert body["upsell_revenue_this_month"] == 0
