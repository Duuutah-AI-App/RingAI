"""Post-call analysis: the quality score is the sum of a fixed rubric, and the
upsell record is backed by the confirmed order (never a model-made-up price)."""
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
FULL = {"order_accuracy": 35, "task_completion": 25, "understanding": 15, "flow": 15, "tone": 10}


# --- rubric ---------------------------------------------------------------

async def test_score_is_the_sum_of_the_rubric(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {
        "score_breakdown": {"order_accuracy": 30, "task_completion": 25, "understanding": 8, "flow": 10, "tone": 9},
        "order_accuracy": "minor_issues", "summary": "ok",
    })
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["quality_score"] == 82
    assert result["score_breakdown"]["understanding"] == 8


async def test_each_part_is_clamped_to_its_maximum(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {
        "score_breakdown": {"order_accuracy": 90, "task_completion": -5, "understanding": "12", "flow": 15.4, "tone": 10},
    })
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["score_breakdown"] == {"order_accuracy": 35, "task_completion": 0, "understanding": 12, "flow": 15, "tone": 10}
    assert result["quality_score"] == 72


async def test_missing_breakdown_falls_back_to_a_plain_score(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"quality_score": 64, "score_breakdown": {"order_accuracy": "x"}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["quality_score"] == 64
    assert "score_breakdown" not in result


# --- upsell ---------------------------------------------------------------

async def test_accepted_upsell_is_priced_from_the_order_line(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"score_breakdown": FULL, "upsell": {"offered_item": "mango lassi", "accepted": True}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"] == {"offered": True, "item": "Mango Lassi", "accepted": True, "revenue_cents": 900}


async def test_declined_upsell_is_offered_but_earns_nothing(monkeypatch):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"score_breakdown": FULL, "upsell": {"offered_item": "Gulab Jamun", "accepted": False}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"] == {"offered": True, "item": "Gulab Jamun", "accepted": False, "revenue_cents": 0}


async def test_accepted_but_not_in_the_order_does_not_count(monkeypatch):
    """The model says "accepted", but the item never reached the order: no revenue."""
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"score_breakdown": FULL, "upsell": {"offered_item": "Gulab Jamun", "accepted": True}})
    result = await analyse_call_transcript(TRANSCRIPT, ORDER)
    assert result["upsell"]["accepted"] is False
    assert result["upsell"]["revenue_cents"] == 0


@pytest.mark.parametrize("upsell", [None, {}, {"offered_item": None}, {"offered_item": "null"}, {"offered_item": "  "}, "yes"])
async def test_no_upsell_offered(monkeypatch, upsell):
    from gemini_service import analyse_call_transcript

    _patch_gemini(monkeypatch, {"score_breakdown": FULL, "upsell": upsell})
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
