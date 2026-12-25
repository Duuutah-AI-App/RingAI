#!/usr/bin/env python3
"""READ-ONLY: list businesses whose stored billing state disagrees with Stripe.

Never writes to Stripe or MongoDB. Run it with a Stripe *restricted* key that
has only Customers: Read and Subscriptions: Read, and a MongoDB user with the
built-in `read` role. Output is IDs, statuses and counts only (no names,
emails, phone numbers or card data).

Findings per business (one row each, several flags possible):
  customer_missing       stored stripe_customer_id doesn't exist for this key
                         (deleted, other mode, or another Stripe account)
  live_without_customer  record says live, but there's no stripe_customer_id
  record_live_stripe_none  record says live, Stripe has no live subscription
                         (calls are being answered without a subscription)
  stripe_live_record_not   Stripe has a live subscription, record says not live
  multiple_live          more than one live subscription (possible double billing)
  subscription_id_mismatch stored stripe_subscription_id isn't the live one

Usage:
  STRIPE_READONLY_KEY=rk_... MONGO_URL=... DB_NAME=... \\
      python backend/scripts/report_billing_mismatches.py [--csv out.csv]
"""
from __future__ import annotations

import argparse
import csv
import os
import sys

LIVE = {"trialing", "active", "past_due", "unpaid", "incomplete", "paused"}
COLLECTIONS = ["restaurants", "clinics", "salons", "home_services", "legal"]
FIELDS = {"_id": 0, "id": 1, "stripe_customer_id": 1, "stripe_subscription_id": 1, "billing_status": 1, "plan": 1}


def classify(record: dict, subscriptions: list | None, customer_missing: bool) -> list[str]:
    """Flags for one business. `subscriptions` is every subscription of its
    customer (any status), or None when it has no customer id."""
    flags = []
    record_live = (record.get("billing_status") or "").lower() in LIVE
    if not record.get("stripe_customer_id"):
        return ["live_without_customer"] if record_live else []
    if customer_missing:
        return ["customer_missing"]
    live = [s for s in subscriptions or [] if (s.get("status") or "") in LIVE]
    if record_live and not live:
        flags.append("record_live_stripe_none")
    if live and not record_live:
        flags.append("stripe_live_record_not")
    if len(live) > 1:
        flags.append("multiple_live")
    stored = record.get("stripe_subscription_id")
    if len(live) == 1 and stored and stored != live[0]["id"]:
        flags.append("subscription_id_mismatch")
    return flags


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only billing mismatch report")
    parser.add_argument("--csv", help="also write the findings to this CSV file")
    args = parser.parse_args()

    key = os.environ.get("STRIPE_READONLY_KEY", "")
    if not key.startswith("rk_"):
        print("Refusing to run: set STRIPE_READONLY_KEY to a restricted read-only key (rk_...).")
        return 2

    import stripe
    from pymongo import MongoClient

    stripe.api_key = key
    db = MongoClient(os.environ["MONGO_URL"])[os.environ.get("DB_NAME", "ringai_db")]

    rows, checked = [], 0
    for name in COLLECTIONS:
        for record in db[name].find({}, FIELDS):
            checked += 1
            customer_id = record.get("stripe_customer_id")
            subs, missing = None, False
            if customer_id:
                try:
                    subs = list(stripe.Subscription.list(customer=customer_id, status="all", limit=100).auto_paging_iter())
                except stripe.InvalidRequestError as e:
                    if "No such customer" not in str(e):
                        raise
                    missing = True
            flags = classify(record, subs, missing)
            if not flags:
                continue
            live = [s for s in subs or [] if s.get("status") in LIVE]
            rows.append({
                "collection": name,
                "business_id": record.get("id"),
                "flags": "|".join(flags),
                "record_status": record.get("billing_status", ""),
                "record_plan": record.get("plan", ""),
                "customer_id": customer_id or "",
                "stored_subscription_id": record.get("stripe_subscription_id") or "",
                "live_subscription_ids": "|".join(s["id"] for s in live),
                "latest_stripe_status": (max(subs, key=lambda s: s.get("created") or 0)["status"] if subs else ""),
            })

    print(f"Businesses checked: {checked}; with findings: {len(rows)}")
    for r in rows:
        print(f"  {r['collection']:<13} {r['business_id']:<30} {r['flags']:<40} "
              f"record={r['record_status']:<10} stripe_latest={r['latest_stripe_status']}")
    if args.csv and rows:
        with open(args.csv, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print(f"Wrote {len(rows)} rows to {args.csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
