"""Versioned price estimates; receipts and reservations are never a bill."""
from __future__ import annotations

import json
import math
import sys
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def pricing():
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[1]))
    return json.loads((root / 'validation' / 'pricing.json').read_text(encoding='utf-8'))


def reservation(entry, seconds=0):
    seconds = max(0, seconds)
    if entry.get('unit') == 'token':
        inputs = math.ceil(seconds * entry.get('audio_tokens_per_second', 25))
        outputs = max(64, math.ceil(seconds * 12))
        return round((inputs * entry['input_cny_per_million'] + outputs * entry['output_cny_per_million']) / 1e6, 8)
    if entry.get('unit') == 'second':
        return round(math.ceil(seconds) * entry['price_cny'], 8)
    return float(entry.get('reservation_cny', 0))


def estimate(model, usage, prices=None):
    prices = pricing() if prices is None else prices
    entry = prices.get('models', {}).get(model)
    result = {'estimate_cny': None, 'price_source': prices.get('source'),
              'price_date': prices.get('price_date'), 'cost_basis': 'unknown'}
    if not entry or not isinstance(usage, dict):
        return result
    result.update(price_source=entry.get('source', result['price_source']),
                  price_date=entry.get('price_date', result['price_date']))
    if entry.get('unit') == 'second':
        duration = usage.get('duration')
        if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
            result.update(estimate_cny=round(duration * entry['price_cny'], 8), cost_basis='receipt_duration')
    elif 'input_cny_per_million' in entry:
        inputs = usage.get('input_tokens', usage.get('prompt_tokens'))
        outputs = usage.get('output_tokens', usage.get('completion_tokens'))
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in (inputs, outputs)):
            result.update(estimate_cny=round((inputs * entry['input_cny_per_million'] + outputs * entry['output_cny_per_million']) / 1e6, 8), cost_basis='receipt_tokens')
    return result
