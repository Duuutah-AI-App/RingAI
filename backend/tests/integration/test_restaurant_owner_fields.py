"""Owners edit their profile through PUT /restaurants/{id} and create a restaurant
through POST /restaurants. Neither may set billing, activation, the AI phone
number (calls are routed by it), POS credentials or Stripe Connect."""

from __future__ import annotations

import pytest

from tests._constants import TENANT_A_ID, TENANT_B_ID

pytestmark = pytest.mark.integration

AUTH_A = {"Authorization": "Bearer tenant_a"}

PRIVILEGED = {
    "billing_status": "active",
    "stripe_customer_id": "cus_someone_else",
    "stripe_subscription_id": "sub_someone_else",
    "is_active": True,
    "status": "active",
    "onboarding_step": 7,
    "onboarding_completed_at": "2026-01-01T00:00:00+00:00",
    "phone_number": "+15559990000",
    "phone_number_id": "pn_someone_else",
    "pos_type": "clover",
    "clover_api_token": "plaintext-token",
    "square_access_token": "plaintext-token",
    "square_connected": True,
    "toast_client_secret": "plaintext",
    "stripe_account_id": "acct_someone_else",
    "stripe_connect_status": "active",
    "prepayment_enabled": True,
    "plan": "PRO",
    "monthly_call_limit": 99999,
}


async def test_update_ignores_privileged_fields(client, two_tenant_with_memberships, patched_server_db):
    before = await patched_server_db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})

    r = client.put(f"/api/restaurants/{TENANT_A_ID}", headers=AUTH_A,
                   json={"name": "Renamed", **PRIVILEGED})

    assert r.status_code == 200, r.text
    after = await patched_server_db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})
    assert after["name"] == "Renamed"
    for field in PRIVILEGED:
        assert after.get(field) == before.get(field), field


async def test_update_with_only_privileged_fields_changes_nothing(client, two_tenant_with_memberships):
    r = client.put(f"/api/restaurants/{TENANT_A_ID}", headers=AUTH_A, json={"billing_status": "active"})
    assert r.status_code == 400


async def test_cannot_take_another_restaurants_phone_number(client, two_tenant_with_memberships, patched_server_db):
    await patched_server_db.restaurants.update_one({"id": TENANT_B_ID}, {"$set": {"phone_number": "+15550001111"}})

    client.put(f"/api/restaurants/{TENANT_A_ID}", headers=AUTH_A,
               json={"name": "A", "phone_number": "+15550001111"})

    a = await patched_server_db.restaurants.find_one({"id": TENANT_A_ID}, {"_id": 0})
    assert a.get("phone_number") != "+15550001111"


def test_create_resets_server_owned_fields():
    from server import RestaurantCreate, SERVER_OWNED_CREATE_DEFAULTS

    data = RestaurantCreate(name="New", **{k: v for k, v in PRIVILEGED.items() if k in RestaurantCreate.model_fields}).model_dump()
    data.update(SERVER_OWNED_CREATE_DEFAULTS)
    assert data["phone_number"] is None
    assert data["clover_api_token"] is None
    assert data["stripe_account_id"] is None
    assert data["prepayment_enabled"] is False
    assert data["status"] == "draft"
    assert data["onboarding_step"] == 1


async def test_create_endpoint_ignores_privileged_fields(client, two_tenant_with_memberships, patched_server_db):
    # Activated, so the request creates a new restaurant instead of resuming a draft.
    await patched_server_db.restaurants.update_one({"id": TENANT_A_ID}, {"$set": {"status": "active", "is_active": True}})
    r = client.post("/api/restaurants", headers=AUTH_A,
                    json={"name": "Brand New", "business_type": "restaurant", **PRIVILEGED})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert rid != TENANT_A_ID
    doc = await patched_server_db.restaurants.find_one({"id": rid}, {"_id": 0})
    assert doc.get("phone_number") is None
    assert doc.get("stripe_account_id") is None
    assert doc.get("clover_api_token") is None
    assert doc.get("status") == "draft"
    assert doc.get("billing_status") in (None, "none")
    assert doc.get("is_active") in (None, False)
