"""Post-call analysis: the upsell record is backed by the confirmed order (never a
model-made-up price), and the quality score is still the model's own 1-100 number."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit


def _patch_gemini(monkeypatch, payload):
    async def _gen(**kwargs):
        return SimpleNamespace(text=json.dumps(payload), usage_metadata=None)

    fake = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=_gen)))
    monkeypatch.setattr("gemini_service._get_client", lambda: fake)


ORDER = {
    "items": [
        {"name": "Chicken Burger", "quantity": 1, "unit_price": 1000, "modifier_total": 0, "subtotal": 1000},
        {"name": "Mango Lassi", "quantity": 2, "unit_price": 450, "modifier_total": 0, "subtotal": 900},
    ],
    "total": 1900,
}
TRANSCRIPT = [{"role": "customer", "text": "one chicken burger"}, {"role": "ai", "text": "Want a mango lassi?"}]
FULL = 90  # quality_score; irrelevant to the upsell tests


# --- quality score unchanged ----------------------------------------------

async def test_quality_score_is_the_models_number(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"quality_score": 64, "summary": "ok"})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["quality_score"] == 64
    assert "score_breakdown" not in result


# --- upsell ---------------------------------------------------------------

async def test_accepted_upsell_is_priced_from_the_order_line(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"quality_score": FULL, "upsell": {"offered_item": "mango lassi", "accepted": True}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"] == {"offered": True, "item": "Mango Lassi", "accepted": True, "revenue_cents": 900}


async def test_declined_upsell_is_offered_but_earns_nothing(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"quality_score": FULL, "upsell": {"offered_item": "Gulab Jamun", "accepted": False}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"] == {"offered": True, "item": "Gulab Jamun", "accepted": False, "revenue_cents": 0}


async def test_accepted_but_not_in_the_order_does_not_count(monkeypatch):
    """The model says "accepted", but the item never reached the order: no revenue."""
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"quality_score": FULL, "upsell": {"offered_item": "Gulab Jamun", "accepted": True}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"]["accepted"] is False
    assert result["upsell"]["revenue_cents"] == 0


@pytest.mark.parametrize("upsell", [None, {}, {"offered_item": None}, {"offered_item": "null"}, {"offered_item": "  "}, "yes"])
async def test_no_upsell_offered(monkeypatch, upsell):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"quality_score": FULL, "upsell": upsell})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"] == {"offered": False, "item": None, "accepted": False, "revenue_cents": 0}


def test_upsell_price_falls_back_to_unit_price_times_quantity():
    from gemini_service import _resolve_upsell

    order = {"items": [{"name": "Coke", "quantity": 3, "unit_price": 300, "modifier_total": 50}]}
    up = _resolve_upsell({"offered_item": "Coke", "accepted": True}, order)
    assert up["revenue_cents"] == 1050


def test_unavailable_analysis_has_no_upsell():
    from gemini_service import _mock_call_analysis

    assert _mock_call_analysis([], None)["upsell"]["offered"] is False
