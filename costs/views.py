from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncMonth
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_http_methods, require_POST

from .categorization import build_signature_index, decide as decide_category
from .forms import CategoryForm, CostForm, StatementUploadForm
from .models import Category, Cost, Statement
from .parsers import parse_statement


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------

DEFAULT_COLORS = ['#6366f1', '#10b981', '#f59e0b', '#0ea5e9']  # indigo, emerald, amber, sky
INTEREST_COLOR = '#ef4444'  # red, reserved for the Interest category

# Each color carries a meaning. The category list under each theme is filled
# live from the DB by ``build_color_themes()`` so renames/recolors show up
# immediately without code changes.
THEME_DEFINITIONS = [
    {'color': '#6366f1', 'label': 'Online & E-commerce'},
    {'color': '#10b981', 'label': 'Food & Daily Life'},
    {'color': '#f59e0b', 'label': 'Home & Wardrobe'},
    {'color': '#0ea5e9', 'label': 'Mobility & Money'},
    {'color': '#ef4444', 'label': 'Bank Charges'},
]


def build_color_themes():
    """Return the theme list with ``categories`` filled in from the DB."""
    by_color: dict[str, list[str]] = {}
    for c in Category.objects.order_by('name'):
        by_color.setdefault(c.color, []).append(c.name)
    return [
        {**t, 'categories': by_color.get(t['color'], [])}
        for t in THEME_DEFINITIONS
    ]

RANGE_CHOICES = [
    ('this_month', 'This month'),
    ('last_3', 'Last 3 months'),
    ('last_6', 'Last 6 months'),
    ('last_year', 'Last year'),
    ('ytd', 'Year to date'),
    ('all', 'All time'),
    ('custom', 'Custom'),
]
DEFAULT_RANGE = 'last_year'


def _resolve_range(request):
    today = date.today()
    rng = request.GET.get('range', DEFAULT_RANGE)
    start = end = None
    if rng == 'this_month':
        start = today.replace(day=1)
        end = today
    elif rng == 'last_3':
        start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        for _ in range(2):
            start = (start - timedelta(days=1)).replace(day=1)
        end = today
    elif rng == 'last_6':
        start = today.replace(day=1)
        for _ in range(5):
            start = (start - timedelta(days=1)).replace(day=1)
        end = today
    elif rng == 'last_year':
        start = today.replace(day=1)
        for _ in range(11):
            start = (start - timedelta(days=1)).replace(day=1)
        end = today
    elif rng == 'ytd':
        start = today.replace(month=1, day=1)
        end = today
    elif rng == 'custom':
        s = parse_date(request.GET.get('start', '')) if request.GET.get('start') else None
        e = parse_date(request.GET.get('end', '')) if request.GET.get('end') else None
        start, end = s, e
    return rng, start, end


@login_required
def dashboard(request):
    rng, start, end = _resolve_range(request)

    # Bar chart always reflects the full RANGE — drill-down doesn't shrink it.
    range_qs = Cost.objects.all()
    if start:
        range_qs = range_qs.filter(date__gte=start)
    if end:
        range_qs = range_qs.filter(date__lte=end)

    monthly = (
        range_qs.annotate(m=TruncMonth('date'))
        .values('m')
        .annotate(total=Sum('amount'))
        .order_by('m')
    )
    monthly_labels = [m['m'].strftime('%b %Y') for m in monthly if m['m']]
    monthly_values = [float(m['total'] or 0) for m in monthly if m['m']]
    monthly_keys = [m['m'].strftime('%Y-%m') for m in monthly if m['m']]

    # Per-theme monthly stacks — used by the "By theme" chart toggle.
    monthly_by_theme = []
    for theme in THEME_DEFINITIONS:
        theme_qs = (
            range_qs.filter(category__color=theme['color'])
            .annotate(m=TruncMonth('date'))
            .values('m')
            .annotate(t=Sum('amount'))
        )
        by_month = {row['m'].strftime('%Y-%m'): float(row['t'] or 0) for row in theme_qs if row['m']}
        monthly_by_theme.append({
            'label': theme['label'],
            'color': theme['color'],
            'values': [by_month.get(k, 0) for k in monthly_keys],
        })
    # Add an "Uncategorized" stack so totals match the "Total" view.
    uncat_qs = (
        range_qs.filter(category__isnull=True)
        .annotate(m=TruncMonth('date'))
        .values('m')
        .annotate(t=Sum('amount'))
    )
    uncat_by_month = {row['m'].strftime('%Y-%m'): float(row['t'] or 0) for row in uncat_qs if row['m']}
    if any(uncat_by_month.values()):
        monthly_by_theme.append({
            'label': 'Uncategorized',
            'color': '#cbd5e1',
            'values': [uncat_by_month.get(k, 0) for k in monthly_keys],
        })

    # KPI cards + category breakdown reflect the drill-down month if set,
    # otherwise the full range.
    drill_month = request.GET.get('month', '')
    drill_label = None
    focus_qs = range_qs
    if drill_month:
        try:
            y, m = drill_month.split('-')
            focus_qs = range_qs.filter(date__year=int(y), date__month=int(m))
            drill_label = date(int(y), int(m), 1).strftime('%B %Y')
        except (ValueError, AttributeError):
            drill_month = ''

    total = focus_qs.aggregate(s=Sum('amount'))['s'] or Decimal('0')
    txn_count = focus_qs.count()

    cat_qs = (
        focus_qs.values('category_id', 'category__name', 'category__color')
        .annotate(total=Sum('amount'))
        .order_by('-total')
    )
    cat_rows = [c for c in cat_qs if (c['total'] or 0) > 0]

    # Optional doughnut-only filter by theme color:
    # ?dcolor=#6366f1&dcolor=#ef4444&...&dcolor=none
    selected_dcolors = [s for s in request.GET.getlist('dcolor') if s]
    if selected_dcolors:
        sel = set(selected_dcolors)
        cat_rows = [
            c for c in cat_rows
            if (c['category__color'] in sel)
            or ('none' in sel and c['category_id'] is None)
        ]

    cat_labels = [c['category__name'] or 'Uncategorized' for c in cat_rows]
    cat_values = [float(c['total'] or 0) for c in cat_rows]
    cat_colors = [c['category__color'] or '#9ca3af' for c in cat_rows]
    cat_ids = [c['category_id'] for c in cat_rows]  # None for uncategorized

    if drill_month:
        try:
            y, m = drill_month.split('-')
            focus_start = date(int(y), int(m), 1)
            focus_end = (focus_start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        except (ValueError, AttributeError):
            focus_start = focus_end = None
        avg_per_month = total
    else:
        n_months = len(monthly_values) or 1
        avg_per_month = total / n_months if n_months else Decimal('0')
        focus_start, focus_end = start, end

    # --- Insights ---

    # vs previous period: same-length window immediately before focus_start
    prev_total = None
    pct_change = None
    if focus_start and focus_end:
        span = focus_end - focus_start
        prev_end = focus_start - timedelta(days=1)
        prev_start = prev_end - span
        prev_total = (
            Cost.objects.filter(date__gte=prev_start, date__lte=prev_end)
            .aggregate(s=Sum('amount'))['s']
        ) or Decimal('0')
        if prev_total and prev_total > 0:
            pct_change = float((total - prev_total) / prev_total * 100)

    # Top merchants — net spend per merchant (purchases minus refunds), matching
    # the category breakdown. Merchants whose net <= 0 are dropped.
    top_merchants_qs = (
        focus_qs.values('name')
        .annotate(t=Sum('amount'), n=Count('id'))
        .order_by('-t')
    )
    top_merchants = [m for m in top_merchants_qs if (m['t'] or 0) > 0][:5]

    # Largest single expense
    largest = focus_qs.filter(amount__gt=0).order_by('-amount').select_related('category').first()

    # Refund summary
    refund_total = focus_qs.filter(amount__lt=0).aggregate(s=Sum('amount'))['s'] or Decimal('0')
    refund_count = focus_qs.filter(amount__lt=0).count()

    context = {
        'range_choices': RANGE_CHOICES,
        'selected_range': rng,
        'start': start,
        'end': end,
        'total': total,
        'avg_per_month': avg_per_month,
        'txn_count': txn_count,
        'drill_month': drill_month,
        'drill_label': drill_label,
        'focus_start': focus_start,
        'focus_end': focus_end,
        'monthly_labels_json': json.dumps(monthly_labels),
        'monthly_values_json': json.dumps(monthly_values),
        'monthly_keys_json': json.dumps(monthly_keys),
        'monthly_by_theme_json': json.dumps(monthly_by_theme),
        'cat_labels_json': json.dumps(cat_labels),
        'cat_values_json': json.dumps(cat_values),
        'cat_colors_json': json.dumps(cat_colors),
        'category_breakdown': list(zip(cat_ids, cat_labels, cat_values, cat_colors)),
        'color_themes': build_color_themes(),
        'selected_dcolors': selected_dcolors,
        'prev_total': prev_total,
        'pct_change': pct_change,
        'top_merchants': top_merchants,
        'largest': largest,
        'refund_total': abs(refund_total) if refund_total else Decimal('0'),
        'refund_count': refund_count,
    }
    return render(request, 'costs/dashboard.html', context)


# ---------------------------------------------------------------------------
# Statements
# ---------------------------------------------------------------------------

@login_required
def statement_list(request):
    # annotate() can disturb default Meta.ordering through GROUP BY — order explicitly.
    statements = (
        Statement.objects.all()
        .annotate(cost_count=Count('costs'), cost_total=Sum('costs__amount'))
        .order_by('-period_start', '-statement_date', '-uploaded_at')
    )
    return render(request, 'costs/statement_list.html', {'statements': statements})


def _serialize_parsed(parsed, filename: str) -> dict:
    """Pack a ParsedStatement into JSON-safe primitives for session storage."""
    def d(v): return v.isoformat() if v else None
    def s(v): return str(v) if v is not None else None
    return {
        'filename': filename,
        'period_start': d(parsed.period_start),
        'period_end':   d(parsed.period_end),
        'statement_date': d(parsed.statement_date),
        'old_balance':    s(parsed.old_balance),
        'new_balance':    s(parsed.new_balance),
        'interest_amount': s(parsed.interest_amount),
        'credit_limit':   s(parsed.credit_limit),
        'available':      s(parsed.available),
        'min_payment':    s(parsed.min_payment),
        'due_date':       d(parsed.due_date),
        'costs': [
            {
                'date': c.date.isoformat(),
                'name': c.name,
                'location': c.location,
                'amount': s(c.amount),
                'is_interest': c.is_interest,
                'is_refund': c.is_refund,
                'needs_currency_fix': c.needs_currency_fix,
            }
            for c in parsed.costs
        ],
    }


def _deserialize_parsed(data: dict):
    """Inverse of _serialize_parsed — returns a ParsedStatement-like SimpleNamespace."""
    from datetime import date as _date
    from types import SimpleNamespace
    def D(v): return _date.fromisoformat(v) if v else None
    def N(v): return Decimal(v) if v is not None else None
    parsed = SimpleNamespace(
        period_start=D(data.get('period_start')),
        period_end=D(data.get('period_end')),
        statement_date=D(data.get('statement_date')),
        old_balance=N(data.get('old_balance')),
        new_balance=N(data.get('new_balance')),
        interest_amount=N(data.get('interest_amount')),
        credit_limit=N(data.get('credit_limit')),
        available=N(data.get('available')),
        min_payment=N(data.get('min_payment')),
        due_date=D(data.get('due_date')),
        costs=[
            SimpleNamespace(
                date=D(c['date']),
                name=c['name'],
                location=c['location'],
                amount=N(c['amount']),
                is_interest=c['is_interest'],
                is_refund=c['is_refund'],
                needs_currency_fix=c['needs_currency_fix'],
            )
            for c in data.get('costs', [])
        ],
    )
    return parsed


@login_required
def statement_upload(request):
    if request.method == 'POST':
        form = StatementUploadForm(request.POST, request.FILES)
        if form.is_valid():
            uploaded = request.FILES['pdf_file']
            try:
                parsed = parse_statement(uploaded)
            except Exception as e:
                messages.error(request, f'Could not parse PDF: {e}')
                return redirect('statement_upload')

            # Check duplicate by period — DON'T save yet.
            if parsed.period_start and parsed.period_end:
                existing = Statement.objects.filter(
                    period_start=parsed.period_start, period_end=parsed.period_end
                ).first()
                if existing:
                    request.session['pending_upload'] = _serialize_parsed(
                        parsed, getattr(uploaded, 'name', '') or ''
                    )
                    return redirect('statement_replace_confirm')

            stmt = _save_statement(uploaded, parsed)
            messages.success(request, 'Statement imported successfully.')
            return redirect('statement_detail', pk=stmt.id)
    else:
        form = StatementUploadForm()
    return render(request, 'costs/statement_upload.html', {'form': form})


def _save_statement(uploaded, parsed) -> Statement:
    """Persist a parsed statement and its costs. The PDF itself is NOT stored.

    On insert, each new cost is matched against existing categorized costs by
    merchant signature: 1-match auto-assigns the category; 2+-match records
    suggestions for the UI to surface; 0-match leaves it uncategorized.
    """
    sig_index = build_signature_index()
    cat_by_id = {c.id: c for c in Category.objects.all()}

    with transaction.atomic():
        stmt = Statement.objects.create(
            original_filename=getattr(uploaded, 'name', '') or '',
            period_start=parsed.period_start,
            period_end=parsed.period_end,
            statement_date=parsed.statement_date,
            old_balance=parsed.old_balance,
            new_balance=parsed.new_balance,
            interest_amount=parsed.interest_amount,
            credit_limit=parsed.credit_limit,
            available=parsed.available,
            min_payment=parsed.min_payment,
            due_date=parsed.due_date,
            has_interest=any(c.is_interest for c in parsed.costs),
            has_refunds=any(c.is_refund for c in parsed.costs),
            refund_count=sum(1 for c in parsed.costs if c.is_refund),
            has_currency_issue=any(c.needs_currency_fix for c in parsed.costs),
            currency_issue_count=sum(1 for c in parsed.costs if c.needs_currency_fix),
        )
        new_costs = []
        for c in parsed.costs:
            cat_id, suggestions = decide_category(c.name, sig_index, cat_by_id)
            new_costs.append(Cost(
                statement=stmt,
                date=c.date,
                name=c.name,
                location=c.location,
                amount=c.amount,
                category_id=cat_id,
                category_suggestions=', '.join(suggestions),
                source=Cost.SOURCE_PDF,
                is_interest=c.is_interest,
                is_refund=c.is_refund,
                needs_currency_fix=c.needs_currency_fix,
            ))
        Cost.objects.bulk_create(new_costs)
    return stmt


@login_required
def statement_replace_confirm(request):
    pending = request.session.get('pending_upload')
    if not pending:
        messages.info(request, 'No pending upload to confirm.')
        return redirect('statement_upload')

    parsed = _deserialize_parsed(pending)
    if not (parsed.period_start and parsed.period_end):
        request.session.pop('pending_upload', None)
        return redirect('statement_upload')

    existing = Statement.objects.filter(
        period_start=parsed.period_start, period_end=parsed.period_end
    ).first()

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'replace':
            # Snapshot manual categorizations/notes from the existing statement
            # so re-importing the same PDF doesn't discard the user's work.
            preserved = {}
            if existing:
                for c in existing.costs.all():
                    if c.category_id or (c.note and c.note.strip()):
                        key = (c.date, c.name, c.location or '', str(c.amount) if c.amount is not None else '')
                        preserved[key] = (c.category_id, c.note)
                existing.delete()

            stmt = _save_statement(
                _NameOnly(pending.get('filename', '')),
                parsed,
            )

            # Re-apply preserved categorizations to matching new rows.
            if preserved:
                restored = 0
                for nc in stmt.costs.all():
                    key = (nc.date, nc.name, nc.location or '', str(nc.amount) if nc.amount is not None else '')
                    if key in preserved:
                        cat_id, note = preserved[key]
                        if cat_id:
                            nc.category_id = cat_id
                            nc.category_suggestions = ''
                        if note:
                            nc.note = note
                        nc.save(update_fields=['category', 'category_suggestions', 'note', 'updated_at'])
                        restored += 1
                if restored:
                    messages.info(request, f'Preserved categories on {restored} matching row{"s" if restored != 1 else ""}.')

            request.session.pop('pending_upload', None)
            messages.success(request, 'Replaced existing statement.')
            return redirect('statement_detail', pk=stmt.id)
        elif action == 'cancel':
            request.session.pop('pending_upload', None)
            messages.info(request, 'Upload cancelled.')
            return redirect('statement_list')

    # Build a quick summary for the confirm page
    new_summary = {
        'period_start': parsed.period_start,
        'period_end':   parsed.period_end,
        'statement_date': parsed.statement_date,
        'cost_count': len(parsed.costs),
        'total': sum((c.amount for c in parsed.costs if c.amount is not None), Decimal('0')),
        'filename': pending.get('filename', ''),
    }
    return render(request, 'costs/statement_replace_confirm.html', {
        'new': new_summary,
        'existing': existing,
    })


class _NameOnly:
    """Stand-in for an UploadedFile when we just need .name (the PDF bytes
    are no longer available — we already parsed everything we need)."""
    def __init__(self, name): self.name = name


@login_required
def statement_detail(request, pk):
    stmt = get_object_or_404(Statement, pk=pk)
    costs = stmt.costs.select_related('category').all()
    categories = Category.objects.all()
    return render(request, 'costs/statement_detail.html', {
        'stmt': stmt,
        'costs': costs,
        'categories': categories,
    })


@login_required
@require_POST
def statement_delete(request, pk):
    stmt = get_object_or_404(Statement, pk=pk)
    stmt.delete()
    messages.success(request, 'Statement deleted.')
    return redirect('statement_list')


@login_required
@require_POST
def statement_dismiss_warning(request, pk, warning):
    stmt = get_object_or_404(Statement, pk=pk)
    field = {
        'interest': 'interest_warning_dismissed',
        'refund': 'refund_warning_dismissed',
        'currency': 'currency_warning_dismissed',
    }.get(warning)
    if not field:
        return HttpResponse(status=400)
    setattr(stmt, field, True)
    stmt.save(update_fields=[field])
    return HttpResponse(status=204)


# ---------------------------------------------------------------------------
# Costs
# ---------------------------------------------------------------------------

@login_required
def cost_list(request):
    qs = Cost.objects.select_related('category', 'statement').all()

    month = request.GET.get('month', '')
    if month:
        try:
            y, m = month.split('-')
            qs = qs.filter(date__year=int(y), date__month=int(m))
        except (ValueError, AttributeError):
            pass

    start_param = parse_date(request.GET.get('start', '') or '')
    end_param = parse_date(request.GET.get('end', '') or '')
    if start_param:
        qs = qs.filter(date__gte=start_param)
    if end_param:
        qs = qs.filter(date__lte=end_param)

    cat = request.GET.get('category', '')
    selected_category_obj = None
    if cat == 'none':
        qs = qs.filter(category__isnull=True)
    elif cat:
        qs = qs.filter(category_id=cat)
        selected_category_obj = Category.objects.filter(pk=cat).first()

    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(Q(name__icontains=q) | Q(location__icontains=q))

    months = (
        Cost.objects.annotate(m=TruncMonth('date'))
        .values_list('m', flat=True)
        .distinct()
        .order_by('-m')
    )
    months = [m for m in months if m]

    total = qs.aggregate(s=Sum('amount'))['s'] or Decimal('0')

    return render(request, 'costs/cost_list.html', {
        'costs': qs,
        'categories': Category.objects.all(),
        'months': months,
        'selected_month': month,
        'selected_category': cat,
        'selected_category_obj': selected_category_obj,
        'start': start_param,
        'end': end_param,
        'q': q,
        'total': total,
    })


@login_required
def cost_add(request):
    if request.method == 'POST':
        form = CostForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.source = Cost.SOURCE_MANUAL
            obj.save()
            messages.success(request, 'Cost added.')
            return redirect('cost_list')
    else:
        initial = {'date': date.today()}
        form = CostForm(initial=initial)
    return render(request, 'costs/cost_form.html', {'form': form, 'mode': 'add'})


@login_required
def cost_edit(request, pk):
    cost = get_object_or_404(Cost, pk=pk)
    if request.method == 'POST':
        form = CostForm(request.POST, instance=cost)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.amount is not None:
                obj.needs_currency_fix = False
            if obj.category_id:
                obj.category_suggestions = ''
            obj.save()
            messages.success(request, 'Cost updated.')
            next_url = request.POST.get('next') or reverse('cost_list')
            return redirect(next_url)
    else:
        form = CostForm(instance=cost)
    return render(request, 'costs/cost_form.html', {
        'form': form,
        'mode': 'edit',
        'cost': cost,
        'next': request.GET.get('next', ''),
    })


@login_required
@require_POST
def cost_delete(request, pk):
    cost = get_object_or_404(Cost, pk=pk)
    cost.delete()
    messages.success(request, 'Cost deleted.')
    next_url = request.POST.get('next') or reverse('cost_list')
    return redirect(next_url)


@login_required
@require_POST
def cost_set_category(request, pk):
    """HTMX endpoint: change a cost's category from a dropdown."""
    cost = get_object_or_404(Cost, pk=pk)
    cat_id = request.POST.get('category')
    if cat_id:
        cost.category = get_object_or_404(Category, pk=cat_id)
    else:
        cost.category = None
    cost.category_suggestions = ''  # user resolved the ambiguity
    cost.save(update_fields=['category', 'category_suggestions', 'updated_at'])
    return JsonResponse({
        'ok': True,
        'category': cost.category.name if cost.category else None,
        'color': cost.category.color if cost.category else None,
    })


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

@login_required
def category_list(request):
    if request.method == 'POST':
        form = CategoryForm(request.POST)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.name.strip().lower() == 'interest':
                obj.color = INTEREST_COLOR
            obj.save()
            messages.success(request, 'Category added.')
            return redirect('category_list')
    else:
        form = CategoryForm(initial={'color': DEFAULT_COLORS[0]})
    cats = Category.objects.annotate(usage=Count('costs')).order_by('name')
    return render(request, 'costs/category_list.html', {
        'categories': cats,
        'form': form,
        'default_colors': DEFAULT_COLORS,
        'color_themes': build_color_themes(),
    })


@login_required
def category_edit(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    if request.method == 'POST':
        form = CategoryForm(request.POST, instance=cat)
        if form.is_valid():
            obj = form.save(commit=False)
            if obj.name.strip().lower() == 'interest':
                obj.color = INTEREST_COLOR
            obj.save()
            messages.success(request, f'"{obj.name}" updated.')
            return redirect('category_list')
    else:
        form = CategoryForm(instance=cat)
    return render(request, 'costs/category_edit.html', {
        'form': form,
        'category': cat,
        'default_colors': DEFAULT_COLORS,
        'color_themes': build_color_themes(),
    })


@login_required
@require_POST
def category_delete(request, pk):
    cat = get_object_or_404(Category, pk=pk)
    name = cat.name
    cat.delete()
    messages.success(request, f'Category "{name}" deleted.')
    return redirect('category_list')
