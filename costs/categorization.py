"""Auto-categorization for newly imported PDF rows.

Strategy: derive a stable merchant "signature" from the transaction name
(stripping wrapper prefixes like ``PAYPAL *``, ``UBR* PENDING.``, ``HFB ECO``
and truncating to the first significant alphabetic token). For each new cost
we look up the same signature across all already-categorized costs:

* exactly one category seen for that signature → assign it
* two or more distinct categories → leave uncategorized and surface the
  candidate names to the user via ``Cost.category_suggestions``
* nothing seen → leave uncategorized

This keeps re-imports stable and never overrides anything the user did
manually.
"""
from __future__ import annotations

import re
from collections import Counter

from .models import Category, Cost

_PREFIX_STRIP = re.compile(
    r'^(PAYPAL|UBR|SUMUP|MOLLIE|ZETTLE|HFB\s+ECO|HFB|IF|AMZN\s+MKTP\s+DE)\s*\*?\s*(PENDING\s*\.?\s*)?',
    re.I,
)
_SEP = re.compile(r'[*./_\-]+')
_GENERIC = {
    'COM', 'INC', 'GMBH', 'GMBHZW', 'INTERNET', 'BILL', 'EUR', 'STR',
    'BERLIN', 'DUBLIN', 'CORK', 'AMSTERDAM', 'TALLINN', 'LUXEMBOURG',
    'PENDING', 'PAYPAL', 'SUMUP', 'BUL', 'BERLI', 'MUNCHEN', 'MUENCHEN',
    'KURS', 'USD',
}


def merchant_signature(name: str) -> str | None:
    s = (name or '').upper()
    s = _PREFIX_STRIP.sub('', s)
    s = _SEP.sub(' ', s)
    tokens = [t for t in s.split() if t.isalpha() and len(t) >= 3 and t not in _GENERIC]
    if not tokens:
        return None
    return tokens[0][:7]


def build_signature_index() -> dict[str, Counter]:
    """Map signature → Counter of category_id, built from existing
    categorized costs in the DB."""
    index: dict[str, Counter] = {}
    for c in Cost.objects.filter(category__isnull=False).values('name', 'category_id'):
        sig = merchant_signature(c['name'])
        if sig:
            index.setdefault(sig, Counter())[c['category_id']] += 1
    return index


def decide(name: str, index: dict[str, Counter], cat_by_id: dict) -> tuple:
    """Return (category_id_to_assign, suggestion_names_list).

    - exactly 1 category in history → (cat_id, [])
    - 2+ → (None, sorted_names)
    - 0 → (None, [])
    """
    sig = merchant_signature(name)
    if not sig:
        return None, []
    cats = index.get(sig)
    if not cats:
        return None, []
    if len(cats) == 1:
        return next(iter(cats)), []
    names = sorted(cat_by_id[cid].name for cid in cats if cid in cat_by_id)
    return None, names
