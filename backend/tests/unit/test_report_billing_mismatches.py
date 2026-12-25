"""The read-only billing mismatch report's classification rules."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "report_billing_mismatches", Path(__file__).resolve().parents[2] / "scripts" / "report_billing_mismatches.py"
)
report = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(report)

pytestmark = pytest.mark.unit


def rec(status="active", customer="cus_a", sub="sub_1"):
    return {"id": "r1", "billing_status": status, "stripe_customer_id": customer, "stripe_subscription_id": sub}


def sub(sub_id="sub_1", status="active"):
    return {"id": sub_id, "status": status}


@pytest.mark.parametrize(
    "record,subs,missing,flags",
    [
        (rec(), [sub()], False, []),
        (rec(status="canceled"), [sub(status="canceled")], False, []),
        (rec(), [sub(status="canceled")], False, ["record_live_stripe_none"]),
        (rec(), [], False, ["record_live_stripe_none"]),
        (rec(status="canceled"), [sub()], False, ["stripe_live_record_not"]),
        (rec(), [sub("sub_1"), sub("sub_2")], False, ["multiple_live"]),
        (rec(sub="sub_old"), [sub("sub_new")], False, ["subscription_id_mismatch"]),
        (rec(), None, True, ["customer_missing"]),
        (rec(customer=None), None, False, ["live_without_customer"]),
        (rec(status="none", customer=None), None, False, []),
    ],
)
def test_classify(record, subs, missing, flags):
    assert report.classify(record, subs, missing) == flags


def test_refuses_without_restricted_key(monkeypatch, capsys):
    monkeypatch.setenv("STRIPE_READONLY_KEY", "sk_test_not_restricted")
    monkeypatch.setattr("sys.argv", ["report"])
    assert report.main() == 2
    assert "restricted" in capsys.readouterr().out
