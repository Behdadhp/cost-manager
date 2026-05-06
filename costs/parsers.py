"""PDF parser for Advanzia 'Gebührenfrei Mastercard Gold' statements.

Strategy: use pdfplumber.extract_words() to get x-coordinates, then bucket each
word into a column (Datum / Beschreibung / Ort / Betrag) based on x0 thresholds
read from the table header.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Optional

import pdfplumber

DATE_RE = re.compile(r'^\d{2}\.\d{2}\.\d{4}$')
AMOUNT_RE = re.compile(r'^-?\d{1,3}(?:\.\d{3})*,\d{2}$')

SKIP_DESCRIPTIONS = {'ALTER SALDO', 'NEUER SALDO', 'EINZAHLUNG'}
INTEREST_DESCRIPTIONS = {'SOLLZINSEN'}


@dataclass
class ParsedCost:
    date: date
    name: str
    location: Optional[str]
    amount: Optional[Decimal]
    is_interest: bool = False
    is_refund: bool = False
    needs_currency_fix: bool = False


@dataclass
class ParsedStatement:
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    statement_date: Optional[date] = None
    old_balance: Optional[Decimal] = None
    new_balance: Optional[Decimal] = None
    interest_amount: Optional[Decimal] = None
    credit_limit: Optional[Decimal] = None
    available: Optional[Decimal] = None
    min_payment: Optional[Decimal] = None
    due_date: Optional[date] = None
    costs: list[ParsedCost] = field(default_factory=list)


def _parse_de_amount(s: str) -> Optional[Decimal]:
    """`1.850,00` → Decimal('1850.00'). Returns None if not parseable."""
    if not s:
        return None
    s = s.strip().replace('\xa0', '')
    if not AMOUNT_RE.match(s):
        return None
    try:
        return Decimal(s.replace('.', '').replace(',', '.'))
    except InvalidOperation:
        return None


def _parse_de_date(s: str) -> Optional[date]:
    s = s.strip()
    if not DATE_RE.match(s):
        return None
    try:
        return datetime.strptime(s, '%d.%m.%Y').date()
    except ValueError:
        return None


def _find_column_boundaries(words):
    """Locate the 'Datum / Beschreibung / Ort / Betrag' header and return x0
    boundaries for each column."""
    by_top: dict[float, list] = {}
    for w in words:
        key = round(w['top'])
        by_top.setdefault(key, []).append(w)
    for top, row in by_top.items():
        texts = [w['text'] for w in row]
        if 'Datum' in texts and 'Beschreibung' in texts and 'Ort' in texts and 'Betrag' in texts:
            row.sort(key=lambda w: w['x0'])
            xs = {w['text']: w['x0'] for w in row}
            return {
                'datum': xs['Datum'],
                'beschreibung': xs['Beschreibung'],
                'ort': xs['Ort'],
                'betrag': xs['Betrag'],
                'top': top,
            }
    return None


def _group_rows(words, header_top: float, tolerance: float = 3.0):
    """Group words into rows by their `top` y-coordinate. Only words below the header."""
    rows: list[list] = []
    for w in sorted(words, key=lambda w: (w['top'], w['x0'])):
        if w['top'] <= header_top + 2:
            continue
        if rows and abs(rows[-1][-1]['top'] - w['top']) <= tolerance:
            rows[-1].append(w)
        else:
            rows.append([w])
    for row in rows:
        row.sort(key=lambda w: w['x0'])
    return rows


def _bucket_row(row, cols):
    """Return (date_str, desc_str, ort_str, amount_str) by x0 thresholds."""
    desc_x = cols['beschreibung'] - 5
    ort_x = cols['ort'] - 5
    betrag_x = cols['betrag'] - 5
    date_words, desc_words, ort_words, amt_words = [], [], [], []
    for w in row:
        if w['x0'] < desc_x:
            date_words.append(w['text'])
        elif w['x0'] < ort_x:
            desc_words.append(w['text'])
        elif w['x0'] < betrag_x:
            ort_words.append(w['text'])
        else:
            amt_words.append(w['text'])
    return (
        ' '.join(date_words).strip(),
        ' '.join(desc_words).strip(),
        ' '.join(ort_words).strip(),
        ' '.join(amt_words).strip(),
    )


def _extract_metadata(text: str, parsed: ParsedStatement) -> None:
    # "Abrechnung vom04.04.2026bis03.05.2026" (text extraction strips spaces)
    m = re.search(r'Abrechnung\s*vom\s*(\d{2}\.\d{2}\.\d{4})\s*bis\s*(\d{2}\.\d{2}\.\d{4})', text)
    if m:
        parsed.period_start = _parse_de_date(m.group(1))
        parsed.period_end = _parse_de_date(m.group(2))

    m = re.search(r'Rechnung\s*vom\s*(\d{2}\.\d{2}\.\d{4})', text)
    if m:
        parsed.statement_date = _parse_de_date(m.group(1))

    m = re.search(r'ALTER SALDO\s+(-?\d{1,3}(?:\.\d{3})*,\d{2})', text)
    if m:
        parsed.old_balance = _parse_de_amount(m.group(1))

    m = re.search(r'NEUER SALDO\s+(-?\d{1,3}(?:\.\d{3})*,\d{2})', text)
    if m:
        parsed.new_balance = _parse_de_amount(m.group(1))

    m = re.search(r'Mindestbetrag\s+f[äa]llig\s+am\s*(\d{2}\.\d{2}\.\d{4})\s+(-?\d{1,3}(?:\.\d{3})*,\d{2})', text)
    if m:
        parsed.due_date = _parse_de_date(m.group(1))
        parsed.min_payment = _parse_de_amount(m.group(2))

    m = re.search(r'Kreditlimit.*?(-?\d{1,3}(?:\.\d{3})*,\d{2})\s*EUR\s*(-?\d{1,3}(?:\.\d{3})*,\d{2})\s*EUR\s*(-?\d{1,3}(?:\.\d{3})*,\d{2})\s*EUR', text, re.DOTALL)
    if m:
        parsed.credit_limit = _parse_de_amount(m.group(1))
        parsed.available = _parse_de_amount(m.group(2))


def parse_statement(pdf_path: str | bytes) -> ParsedStatement:
    parsed = ParsedStatement()
    full_text_parts: list[str] = []

    with pdfplumber.open(pdf_path) as pdf:
        column_anchor = None
        for page in pdf.pages:
            page_text = page.extract_text() or ''
            full_text_parts.append(page_text)

            words = page.extract_words(use_text_flow=True)
            cols = _find_column_boundaries(words)
            if cols:
                column_anchor = cols

            if not column_anchor:
                continue

            # On pages without a header, still attempt to parse rows using the
            # last seen column anchor (page 2 of Advanzia statements).
            header_top = cols['top'] if cols else -1
            rows = _group_rows(words, header_top)

            for row in rows:
                date_s, desc_s, ort_s, amt_s = _bucket_row(row, column_anchor)

                if not desc_s and not amt_s:
                    continue

                upper_desc = desc_s.upper().strip()

                if upper_desc in SKIP_DESCRIPTIONS:
                    continue
                if upper_desc.startswith('MINDESTBETRAG'):
                    continue
                if upper_desc.startswith('GESETZLICHE') or upper_desc.startswith('BITTE BEACHTEN'):
                    continue
                if not desc_s:
                    continue

                d = _parse_de_date(date_s) if date_s else None
                if not d:
                    continue

                amount = _parse_de_amount(amt_s) if amt_s else None
                needs_fix = amount is None and bool(amt_s)

                is_interest = upper_desc in INTEREST_DESCRIPTIONS
                is_refund = amount is not None and amount < 0

                parsed.costs.append(
                    ParsedCost(
                        date=d,
                        name=desc_s,
                        location=ort_s or None,
                        amount=amount,
                        is_interest=is_interest,
                        is_refund=is_refund,
                        needs_currency_fix=needs_fix,
                    )
                )

    full_text = '\n'.join(full_text_parts)
    _extract_metadata(full_text, parsed)
    parsed.interest_amount = next(
        (c.amount for c in parsed.costs if c.is_interest and c.amount is not None), None
    )
    return parsed
